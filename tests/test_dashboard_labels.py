"""Keep the monitor's compact labels without hiding actual telemetry warnings."""
import json
import os
from pathlib import Path
import re
import subprocess

from qml_support import qml_runner

QML = Path(__file__).resolve().parents[1] / 'contents/ui/main.qml'


UI_IMPORT = 'import ' + json.dumps(QML.parent.as_uri()) + ' as MonitorUi\n'


def test_main_section_headings_share_the_raised_ice_blue_style(tmp_path):
    runner = qml_runner(tmp_path)
    assert runner is not None
    source = QML.read_text()
    headings = re.findall(r'^ +SectionHeading \{[^\n]*text: "(?:KI-DIENSTE|GPU-AUSLASTUNG|NETZWERK)"[^\n]+', source, re.M)
    assert len(headings) == 3
    headings = '\n'.join(heading.replace('SectionHeading {', f'MonitorUi.SectionHeading {{ objectName: "heading{i}";', 1)
                         for i, heading in enumerate(headings))
    test = tmp_path / 'tst_section_headings.qml'
    test.write_text('''import QtQuick
import QtTest
''' + UI_IMPORT + '''
Item {
    id: root; width: 900; height: 60
''' + headings + '''
    TestCase {
        name: "SectionHeadings"; when: windowShown
        function test_heading_style() {
            for (var i = 0; i < 3; i++) {
                var heading = findChild(root, "heading"+i)
                compare(heading.color, Qt.color("#B7D6E6"))
                compare(heading.style, Text.Raised)
                compare(heading.styleColor, Qt.color("#4D697D"))
                compare(heading.font.pixelSize, 30)
                verify(heading.font.underline, heading.text + " is not underlined")
                var shadow = findChild(heading, "headingShadow")
                verify(shadow !== null, heading.text + " has no drop shadow")
                compare(shadow.text, heading.text)
                compare(shadow.color, Qt.color("#AA172838"))
                verify(shadow.x > 0 && shadow.y > 0 && shadow.z < 0)
                verify(shadow.Accessible.ignored)
            }
        }
    }
}
''')
    result = subprocess.run([runner, '-input', str(test)],
                            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'},
                            capture_output=True, text=True, errors='replace', timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr


def test_charts_keep_only_endpoint_time_labels():
    source = QML.read_text()
    assert '−1 MIN' not in source
    assert source.count('text: "−2 MIN"') == 3
    assert source.count('text: root.historyFilling() ? "JETZT · "') == 3
    assert 'SKALEN UNABHÄNGIG' not in source
    assert 'RUHE' not in source


def test_header_shows_freshness_only_when_there_is_a_warning(tmp_path):
    runner = qml_runner(tmp_path)
    assert runner is not None
    source = QML.read_text()
    functions = source[source.index('    function telemetryAge()'):source.index('    // Four largest')]
    functions += source[source.index('    function refreshClock()'):source.index('    function serviceToneColor(')]
    header = source.split('            // --- Header ---\n', 1)[1].split('            Rectangle { Layout.fillWidth:', 1)[0]
    header = header.replace('id: telemetryLabel', 'id: telemetryLabel; objectName: "freshnessLabel"')
    logic = json.dumps(str(QML.parent.parent / 'code/monitor_logic.js'))
    test = tmp_path / 'tst_header.qml'
    test.write_text('''import QtQuick
import QtQuick.Layouts
import QtTest
import org.kde.plasma.core as PlasmaCore
import ''' + logic + ''' as MonitorLogic
Item {
    id: root; width: 900; height: 58
    property string currentTime: "09:30"
    property color cyan: "cyan"
    property color warning: "yellow"
    property color ink: "white"
    property color muted: "gray"
    property double telemetryNowMs: 100000
    property double lastCpuTelemetryMs: 0
    property double lastGpuTelemetryMs: 100000
    property double lastNetworkTelemetryMs: 100000
''' + functions + header + '''
    TestCase {
        name: "HeaderLabels"; when: windowShown
        function test_freshness_banner() {
            var label = findChild(root,"freshnessLabel")
            verify(label !== null)
            compare(label.text, "ABFRAGE WARTET")
            verify(label.visible)
            root.lastCpuTelemetryMs = 85000
            compare(label.text, "")
            verify(!label.visible)
            root.lastCpuTelemetryMs = 84000
            compare(label.text, "ABFRAGE ALT 16 s")
            verify(label.visible)
            root.lastCpuTelemetryMs = 100000
            compare(label.text, "")
            verify(!label.visible)
        }
        function test_header_keeps_title_and_clock_without_subtitle() {
            var texts = []
            function readTexts(item) {
                if (typeof item.text === "string" && item.text !== "") texts.push(item.text)
                for (var i = 0; i < item.children.length; i++) readTexts(item.children[i])
            }
            readTexts(root.children[0])
            verify(texts.indexOf("SKYBOX") >= 0)
            verify(texts.indexOf("09:30") >= 0)
            compare(texts.filter(function(text) { return text.indexOf("AIEX") >= 0 }).length, 0)
        }
    }
}
''')
    result = subprocess.run([runner, '-input', str(test)],
                            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'},
                            capture_output=True, text=True, errors='replace', timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr


def test_network_chart_captions_are_large_and_clear_of_the_plots(tmp_path):
    runner = qml_runner(tmp_path)
    assert runner is not None
    source = QML.read_text()
    section = source.split('// --- NETWORK section with split sub-charts ---', 1)[1]
    section = section[:section.index('\n            }') + len('\n            }')]
    section = section.replace('SectionHeading {', 'MonitorUi.SectionHeading {')
    rates = source[source.index('    function networkPeak('):source.index('    function fmtGiB(')]
    test = tmp_path / 'tst_network_captions.qml'
    test.write_text('''import QtQuick
import QtQuick.Layouts
import QtTest
''' + UI_IMPORT + 'import ' + json.dumps((QML.parent.parent / 'code/monitor_logic.js').as_uri()) + ' as MonitorLogic\n' + '''
Item {
    id: root; width: 984; height: 288
    property color ink: "white"
    property color cyan: "cyan"
    property color violet: "violet"
    property color muted: "gray"
    property var palette: ({})
    property var downHistory: []
    property var upHistory: []
    property real downloadScaleBytesPerSecond: 1000000
    property real uploadScaleBytesPerSecond: 1000000
    property real downloadGridStepMbit: 4
    property real uploadGridStepMbit: 4
    property real down: 150000
    property real up: 12500
    property bool networkAvailable: true
    property real telemetryNowMs: 1000
    property real lastNetworkTelemetryMs: 1000
    function historyFilling() { return false }
''' + rates + section.replace('Item {', 'Item { id: network; anchors.fill: parent;', 1)
              .replace('id: networkTitle;', 'id: networkTitle; objectName: "networkTitle";')
              .replace('text: "DOWNLOAD · ', 'objectName: "downloadCaption"; text: "DOWNLOAD · ')
              .replace('text: "UPLOAD · ', 'objectName: "uploadCaption"; text: "UPLOAD · ')
              .replace('id: downRate;', 'id: downRate; objectName: "downRate";')
              .replace('id: upRate;', 'id: upRate; objectName: "upRate";')
              .replace('id: downGraph', 'id: downGraph; objectName: "downGraph"')
              .replace('id: upGraph', 'id: upGraph; objectName: "upGraph"') + '''
    TestCase {
        name: "NetworkCaptions"; when: windowShown
        function test_captions_fit_both_charts() {
            var title = findChild(network, "networkTitle")
            var down = findChild(network, "downloadCaption")
            var up = findChild(network, "uploadCaption")
            compare(down.font.pixelSize, up.font.pixelSize)
            verify(down.font.pixelSize >= title.font.pixelSize - 5)
            verify(down.font.pixelSize < title.font.pixelSize)
            root.width = 820; root.height = 230
            for (var pair of [[down, "downGraph"], [up, "upGraph"]]) {
                var caption = pair[0], plot = findChild(network, pair[1])
                verify(caption.implicitWidth <= caption.width, caption.text)
                verify(caption.y + caption.height < plot.y, caption.text + " overlaps plot")
                verify(plot.height > 0)
            }
        }
        function test_live_value_in_each_caption_row() {
            root.width = 820; root.height = 230
            var downRate = findChild(network, "downRate")
            var upRate = findChild(network, "upRate")
            verify(downRate && upRate, "Each chart needs its own live value above the plot")
            compare(downRate.text, "1.2 MBIT/S")
            compare(upRate.text, "100 KBIT/S")
            root.down = 0
            compare(downRate.text, "0 KBIT/S")
            compare(upRate.text, "100 KBIT/S")
            root.telemetryNowMs = 7000
            compare(downRate.text, "KEINE DATEN")
            compare(upRate.text, "KEINE DATEN")
            for (var row of [[downRate, "downloadCaption", "downGraph"],
                             [upRate, "uploadCaption", "upGraph"]]) {
                var rate = row[0], caption = findChild(network, row[1]), plot = findChild(network, row[2])
                compare(rate.parent, plot.parent)
                fuzzyCompare(rate.y + rate.baselineOffset, caption.y + caption.baselineOffset, 0.1)
                verify(caption.x + caption.implicitWidth < rate.x, "Caption and value must fit in one row")
                verify(rate.x + rate.width <= plot.x + plot.width)
                verify(rate.y + rate.height < plot.y, "Live value overlaps the plot")
            }
        }
    }
}
''')
    result = subprocess.run([runner, '-input', str(test)],
                            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'},
                            capture_output=True, text=True, errors='replace', timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr
