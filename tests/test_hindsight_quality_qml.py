import json
import os
from pathlib import Path
import shutil
import subprocess

from qml_support import qml_runner

ROOT = Path(__file__).parents[1]

BASE_METRICS = {'correct': {'num': 38, 'den': 52}, 'evidence': {'num': 41, 'den': 52},
                'stale_as_current': {'num': 4, 'den': 20}, 'abstain_ok': {'num': 7, 'den': 8}}
SUITE = {'name': 'hindsight-antwort-qa', 'version': 'v1', 'cases': 60, 'as_of': '2026-12-08'}
BASELINE = {'run_id': '20261208T234100', 'finished_at': '2026-12-08T23:41:07+01:00',
            'suite_version': 'v1', 'metrics': BASE_METRICS}
FIRST = {'status': 'ok', 'suite': SUITE, 'baseline': BASELINE, 'noise': {'flips': 2, 'of': 60},
         'run': {'id': '20261208T234100', 'started_at': '2026-12-08T23:20:00+01:00',
                 'finished_at': '2026-12-08T23:41:07+01:00', 'answer_model': 'gpt-6.2-sol',
                 'recall': 'low · 2048 Tokens · observation,world'},
         'metrics': BASE_METRICS}
LATER = dict(FIRST, run=dict(FIRST['run'], id='20270109T053000', finished_at='2027-01-09T05:30:00+01:00'),
             metrics={'correct': {'num': 41, 'den': 52}, 'evidence': {'num': 41, 'den': 52},
                      'stale_as_current': {'num': 2, 'den': 20}, 'abstain_ok': {'num': 6, 'den': 8}},
             paired={'better': 5, 'worse': 2, 'p_value': 0.4531, 'improvement_proven': False})
FAILED_LATER = dict(LATER, last_attempt={'at': '2027-02-01T05:30:00+01:00', 'status': 'failed'})


def test_quality_does_not_poll_consolidation_statistics():
    source = (ROOT / 'contents/ui/main.qml').read_text()
    assert 'hindsight_observation_health.py' not in source
    assert 'obsHealthSource' not in source
    assert 'id: aiServicesSource' in source
    assert 'id: hindsightQualityCard' in source


def test_recall_check_button_is_removed_everywhere():
    """The manual JETZT PRÜFEN recall check is gone, not hidden."""
    assert not (ROOT / 'contents/code/hindsight_quality.py').exists()
    for rel in ('contents/ui/HindsightQuality.qml', 'contents/ui/main.qml', 'contents/code/monitor_logic.js', 'README.md'):
        text = (ROOT / rel).read_text()
        for gone in ('JETZT PRÜFEN', 'hindsight_quality.py', 'hindsightQualityCheckButton', 'ABRUF TOP 5',
                     'startCheck', 'hindsight-quality.json', 'PRÜFUNG LÄUFT'):
            assert gone not in text, (rel, gone)
    row = (ROOT / 'contents/ui/HindsightQuality.qml').read_text()
    assert 'QQC2.Button' not in row and 'MouseArea' not in row and 'onClicked' not in row


def test_quality_row_polls_summary_and_shows_values_deltas_and_time(tmp_path):
    ui = tmp_path / 'widget/ui'
    code = tmp_path / 'widget/code'
    ui.mkdir(parents=True)
    code.mkdir()
    shutil.copyfile(ROOT / 'contents/ui/HindsightQuality.qml', ui / 'HindsightQuality.qml')
    shutil.copyfile(ROOT / 'contents/code/monitor_logic.js', code / 'monitor_logic.js')
    payloads = [{'status': 'missing'}, FIRST, LATER, FAILED_LATER, 'not json']
    (code / 'payloads.json').write_text(json.dumps(payloads, ensure_ascii=False))
    (code / 'hindsight_answer_quality.py').write_text('''import json
from pathlib import Path
here = Path(__file__).parent
count = here / 'count'
n = int(count.read_text()) + 1 if count.exists() else 1
count.write_text(str(n))
payloads = json.loads((here / 'payloads.json').read_text())
item = payloads[min(n, len(payloads)) - 1]
print(item if isinstance(item, str) else json.dumps(item, ensure_ascii=False))
''')
    qml = '''import QtQuick
import QtTest
import "widget/ui" as Monitor
Item {
    width: 950; height: 48  // live row is ~955 px wide (1040 px applet)
    Monitor.HindsightQuality { id: row; width: parent.width }
    TestCase {
        name: "HindsightQuality"; when: windowShown
        function test_values() {
            var status = findChild(row, "hindsightQualityStatus")
            var stamp = findChild(row, "hindsightQualityStamp")
            verify(findChild(row, "hindsightQualityCheckButton") === null)
            compare(row.height, 28)
            compare(row.pollIntervalMs, 300000)
            tryCompare(status, "plainText", "NOCH NICHT GEMESSEN", 4000)
            compare(stamp.text, "")
            verify(row.detail.indexOf("Noch keine") === 0)

            row.poll()
            tryCompare(status, "plainText", "RICHTIG 38/52 · BELEGE 41/52 · VERALTET 4/20 · ENTHALTUNG 7/8", 4000)
            compare(stamp.text, "08.12.2026 23:41")
            verify(status.text.indexOf("▲") < 0 && status.text.indexOf("▼") < 0)
            verify(row.detail.indexOf("Ausgangsmessung") >= 0)
            verify(status.x + status.width <= stamp.x)
            if (status.fontInfo.family === "DejaVu Sans Mono") verify(!status.truncated, status.fontInfo.family)

            row.poll()
            tryCompare(status, "plainText", "RICHTIG 41/52 ▲3 · BELEGE 41/52 · VERALTET 2/20 ▼2 · ENTHALTUNG 6/8 ▼1", 4000)
            compare(stamp.text, "09.01.2027 05:30")
            verify(status.text.indexOf('<font color="#39ff14">RICHTIG 41/52 ▲3</font>') >= 0, status.text)
            verify(status.text.indexOf('<font color="#39ff14">VERALTET 2/20 ▼2</font>') >= 0, status.text)
            verify(status.text.indexOf('<font color="#ffd166">ENTHALTUNG 6/8 ▼1</font>') >= 0, status.text)
            verify(status.text.indexOf('<font color="#e8f7ff">BELEGE 41/52</font>') >= 0, status.text)
            verify(row.detail.indexOf("5 besser · 2 schlechter") >= 0, row.detail)
            verify(row.detail.indexOf("Basis 38/52") >= 0, row.detail)
            verify(status.x + status.width <= stamp.x)
            if (status.fontInfo.family === "DejaVu Sans Mono") verify(!status.truncated, status.fontInfo.family)

            row.poll()
            tryCompare(stamp, "text", "FEHLER 01.02.2027 05:30", 4000)
            compare(String(stamp.color), "#ffd166")
            compare(status.plainText, "RICHTIG 41/52 ▲3 · BELEGE 41/52 · VERALTET 2/20 ▼2 · ENTHALTUNG 6/8 ▼1")
            verify(status.x + status.width <= stamp.x)
            if (status.fontInfo.family === "DejaVu Sans Mono") verify(!status.truncated, status.fontInfo.family)
            verify(row.detail.indexOf("fehlgeschlagen") >= 0)

            row.poll()
            tryCompare(status, "plainText", "KEINE DATEN", 4000)
            compare(stamp.text, "")
            compare(String(status.color), "#ffd166")
            verify(row.detail.indexOf("undefined") < 0)
        }
    }
}
'''
    (tmp_path / 'tst_hindsight_quality.qml').write_text(qml)
    run = subprocess.run([qml_runner(tmp_path), '-input', str(tmp_path)], capture_output=True, timeout=30,
                         env=dict(os.environ, QT_QPA_PLATFORM='offscreen', TZ='Europe/Vienna'))
    assert run.returncode == 0, (run.stdout + run.stderr).decode(errors='replace')
    assert (code / 'count').read_text() == '5'


def test_helper_is_time_bounded_and_uses_bounded_source_names():
    source = (ROOT / 'contents/ui/HindsightQuality.qml').read_text()
    assert 'property string command: "timeout -k 2s 15s python3 -I " + MonitorLogic.shellQuote(scriptPath)' in source
    assert '" # skybox-quality-" + (requestId % 4)' in source
    assert 'property int watchdogMs: 30000' in source


def test_hung_poll_is_abandoned_keeps_values_and_ignores_late_data(tmp_path):
    """A helper that never exits is ended by the watchdog; the last values stay and its late
    output (or any other source name) cannot overwrite the row."""
    ui = tmp_path / 'widget/ui'
    code = tmp_path / 'widget/code'
    ui.mkdir(parents=True)
    code.mkdir()
    shutil.copyfile(ROOT / 'contents/ui/HindsightQuality.qml', ui / 'HindsightQuality.qml')
    shutil.copyfile(ROOT / 'contents/code/monitor_logic.js', code / 'monitor_logic.js')
    (code / 'payloads.json').write_text(json.dumps([FIRST, LATER], ensure_ascii=False))
    (code / 'hindsight_answer_quality.py').write_text('''import json, time
from pathlib import Path
here = Path(__file__).parent
count = here / 'count'
n = int(count.read_text()) + 1 if count.exists() else 1
count.write_text(str(n))
payloads = json.loads((here / 'payloads.json').read_text())
if n == 2:
    time.sleep(3)  # hangs far beyond the test watchdog, then prints a result nobody may use
    print(json.dumps({'status': 'missing'}))
else:
    print(json.dumps(payloads[0 if n == 1 else 1], ensure_ascii=False))
''')
    late = json.dumps({'status': 'missing'})
    qml = '''import QtQuick
import QtTest
import "widget/ui" as Monitor
Item {
    width: 950; height: 48
    Monitor.HindsightQuality { id: row; width: parent.width; watchdogMs: 400 }
    TestCase {
        name: "HindsightQualityWatchdog"; when: windowShown
        function test_watchdog() {
            var status = findChild(row, "hindsightQualityStatus")
            tryCompare(status, "plainText", "RICHTIG 38/52 · BELEGE 41/52 · VERALTET 4/20 · ENTHALTUNG 7/8", 4000)
            verify(!row.polling)
            var firstCommand = row.helperCommand

            row.poll()                       // second helper call hangs
            verify(row.polling)
            var hungCommand = row.helperCommand
            verify(hungCommand !== firstCommand)
            row.poll()                       // a poll while busy must not start a second request
            compare(row.helperCommand, hungCommand)
            tryCompare(row, "polling", false, 2000)    // watchdog ended it
            compare(status.plainText, "RICHTIG 38/52 · BELEGE 41/52 · VERALTET 4/20 · ENTHALTUNG 7/8")

            // Late output of the abandoned request and data under any other name are ignored.
            row.handleData(hungCommand, { "stdout": 'LATE', "exit code": 0 })
            row.handleData("stale-name", { "stdout": 'LATE', "exit code": 0 })
            compare(status.plainText, "RICHTIG 38/52 · BELEGE 41/52 · VERALTET 4/20 · ENTHALTUNG 7/8")
            wait(3200)                        // the hung helper finishes meanwhile
            compare(status.plainText, "RICHTIG 38/52 · BELEGE 41/52 · VERALTET 4/20 · ENTHALTUNG 7/8")

            row.poll()                       // the next scheduled poll works normally
            tryCompare(status, "plainText", "RICHTIG 41/52 ▲3 · BELEGE 41/52 · VERALTET 2/20 ▼2 · ENTHALTUNG 6/8 ▼1", 4000)
            verify(!row.polling)
        }
    }
}
'''.replace("'LATE'", json.dumps(late))
    (tmp_path / 'tst_hindsight_quality_watchdog.qml').write_text(qml)
    run = subprocess.run([qml_runner(tmp_path), '-input', str(tmp_path)], capture_output=True, timeout=40,
                         env=dict(os.environ, QT_QPA_PLATFORM='offscreen', TZ='Europe/Vienna'))
    assert run.returncode == 0, (run.stdout + run.stderr).decode(errors='replace')
    assert (code / 'count').read_text() == '3'
