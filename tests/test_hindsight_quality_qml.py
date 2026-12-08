import os
from pathlib import Path
import shutil
import subprocess

from qml_support import qml_runner

ROOT = Path(__file__).parents[1]


def test_quality_does_not_poll_consolidation_statistics():
    source = (ROOT / 'contents/ui/main.qml').read_text()
    assert 'hindsight_observation_health.py' not in source
    assert 'obsHealthSource' not in source
    assert 'id: aiServicesSource' in source
    assert 'id: hindsightQualityCard' in source


def test_quality_button_runs_fresh_check_on_click_only_and_handles_error(tmp_path):
    ui = tmp_path / 'widget/ui'
    code = tmp_path / 'widget/code'
    ui.mkdir(parents=True)
    code.mkdir()
    shutil.copyfile(ROOT / 'contents/ui/HindsightQuality.qml', ui / 'HindsightQuality.qml')
    shutil.copyfile(ROOT / 'contents/code/monitor_logic.js', code / 'monitor_logic.js')
    (code / 'hindsight_quality.py').write_text('''import json, time
from pathlib import Path
p = Path(__file__).with_name('count')
n = int(p.read_text()) + 1 if p.exists() else 1
p.write_text(str(n))
time.sleep(.25)
print(json.dumps({'status':'ok','hits':9,'total':12,'suite':'fixture-v1','fingerprint':'a'*64,
                  'api_version':'1.3.1','checked_at':'2026-12-08T17:00:00+01:00'} if n == 1 else {'status':'error'}))
''')
    qml = '''import QtQuick
import QtTest
import "widget/ui" as Monitor
Item {
    width: 530; height: 48
    Monitor.HindsightQuality { id: row; width: parent.width }
    TestCase {
        name: "HindsightQuality"; when: windowShown
        function test_click() {
            var button = findChild(row, "hindsightQualityCheckButton")
            var label = findChild(row, "hindsightQualityStatus")
            verify(button !== null)
            compare(label.text, "NOCH NICHT GEMESSEN")
            wait(350)
            compare(label.text, "NOCH NICHT GEMESSEN")
            verify(button.x >= label.x + label.width)
            mouseClick(button)
            compare(button.enabled, false)
            compare(label.text, "PRÜFUNG LÄUFT …")
            mouseClick(button)
            tryCompare(label, "text", "ABRUF TOP 5: 9/12", 4000)
            compare(button.enabled, true)
            verify(row.detail.indexOf("fixture-v1") >= 0)
            mouseClick(button)
            tryCompare(label, "text", "PRÜFUNG FEHLGESCHLAGEN", 4000)
            compare(button.enabled, true)
            verify(row.detail.indexOf("9/12") >= 0)
        }
    }
}
'''
    (tmp_path / 'tst_hindsight_quality.qml').write_text(qml)
    run = subprocess.run([qml_runner(tmp_path), '-input', str(tmp_path)], capture_output=True,
                         timeout=15, env=dict(os.environ, QT_QPA_PLATFORM='offscreen'))
    assert run.returncode == 0, (run.stdout + run.stderr).decode(errors='replace')
    assert (code / 'count').read_text() == '2'
