"""Keep the monitor's compact labels without hiding actual telemetry warnings."""
import json
import os
from pathlib import Path
import subprocess

from qml_support import qml_runner

QML = Path(__file__).resolve().parents[1] / 'contents/ui/main.qml'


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
