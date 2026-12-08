from pathlib import Path

from qml_support import qml_runner
import subprocess

ROOT = Path(__file__).parents[1]


def test_quality_does_not_poll_consolidation_statistics():
    source = (ROOT / 'contents/ui/main.qml').read_text()
    assert 'hindsight_observation_health.py' not in source
    assert 'obsHealthSource' not in source
    assert 'id: aiServicesSource' in source


def test_quality_row_shows_unmeasured_without_old_values(tmp_path):
    source = (ROOT / 'contents/ui/main.qml').read_text()
    start = source.index('                    Rectangle {\n                        id: hindsightQualityCard') if 'id: hindsightQualityCard' in source else source.index('                    Rectangle {\n                        id: obsCondenseCard')
    end = source.index('                    ClaudeUsage {', start)
    card = source[start:end]
    qml = '''import QtQuick
import QtTest
import org.kde.plasma.core as PlasmaCore
Item {
    id: root
    width: 560; height: 48
    property color muted: "#a7b9c8"
    property color neonGreen: "#39FF14"
    property color quietBorder: "#556677"
    property color warning: "#FFD166"
    property bool obsHealthUnavailable: false
    function obsCondenseDetail() { return "ERFASST 90%" }
    function obsCondenseLabel() { return "ERFASST 90% · VERDICHTET 32% · Ø 1.7 BELEGE" }
''' + card + '''
    TestCase {
        name: "HindsightQuality"; when: windowShown
        function test_no_measurement() {
            var card = root.children[0]
            compare(card.children[1].text, "HINDSIGHT QUALITÄT")
            compare(card.children[2].text, "NOCH NICHT GEMESSEN")
            compare(card.children[2].color, root.muted)
            compare(card.border.color, root.quietBorder)
            verify(card.children[2].x >= card.children[1].x + card.children[1].implicitWidth)
            verify(card.children[2].width >= card.children[2].implicitWidth)
        }
    }
}
'''
    (tmp_path / 'tst_hindsight_quality.qml').write_text(qml)
    run = subprocess.run([qml_runner(tmp_path), '-input', str(tmp_path)], capture_output=True)
    assert run.returncode == 0, (run.stdout + run.stderr).decode(errors='replace')
