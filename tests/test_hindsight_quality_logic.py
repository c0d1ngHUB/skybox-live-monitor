"""Pure formatting of the HINDSIGHT QUALITÄT row, executed with node."""
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).parents[1]
LOGIC = ROOT / 'contents/code/monitor_logic.js'

METRICS = {'correct': {'num': 38, 'den': 52}, 'evidence': {'num': 41, 'den': 52},
           'stale_as_current': {'num': 4, 'den': 20}, 'abstain_ok': {'num': 7, 'den': 8}}
PAYLOAD = {'status': 'ok', 'suite': {'name': 'hindsight-antwort-qa', 'version': 'v1', 'cases': 60, 'as_of': '2026-12-08'},
           'run': {'id': 'r2', 'started_at': '2027-01-01T05:00:00+01:00', 'finished_at': '2027-01-01T05:31:00+01:00',
                   'answer_model': 'gpt-6.2-sol', 'recall': 'low · 2048 Tokens'},
           'metrics': {'correct': {'num': 40, 'den': 52}, 'evidence': {'num': 41, 'den': 52},
                       'stale_as_current': {'num': 5, 'den': 20}, 'abstain_ok': {'num': 8, 'den': 8}},
           'baseline': {'run_id': 'r1', 'finished_at': '2026-12-08T23:41:07+01:00', 'suite_version': 'v1',
                        'metrics': METRICS},
           'paired': {'better': 3, 'worse': 1, 'p_value': 0.625, 'improvement_proven': False},
           'noise': {'flips': 2, 'of': 60}}


def call(function, *args):
    script = (f'const m=require({json.dumps(str(LOGIC))});'
              f'console.log(JSON.stringify(m.{function}(...{json.dumps(args, ensure_ascii=False)})));')
    out = subprocess.check_output(['node', '-e', script], text=True, env=dict(os.environ, TZ='Europe/Vienna'))
    return json.loads(out)


def test_stamp_is_local_date_and_time_or_empty():
    assert call('hindsightQualityStamp', '2026-12-08T22:41:07Z') == '08.12.2026 23:41'
    assert call('hindsightQualityStamp', '2027-07-01T05:30:00+02:00') == '01.07.2027 05:30'
    for bad in ('', 'gestern', None, 5):
        assert call('hindsightQualityStamp', bad) == ''


def test_deltas_mark_direction_and_meaning_per_metric():
    views = call('hindsightQualityMetrics', PAYLOAD)
    assert [(v['label'], v['value'], v['delta'], v['trend'], v['base']) for v in views] == [
        ('RICHTIG', '40/52', '▲2', 'better', '38/52'),
        ('BELEGE', '41/52', '', 'same', '41/52'),
        # More stale answers is worse even though the number went up.
        ('VERALTET', '5/20', '▲1', 'worse', '4/20'),
        ('ENTHALTUNG', '8/8', '▲1', 'better', '7/8'),
    ]
    assert call('hindsightQualityText', PAYLOAD) == 'RICHTIG 40/52 ▲2 · BELEGE 41/52 · VERALTET 5/20 ▲1 · ENTHALTUNG 8/8 ▲1'
    styled = call('hindsightQualityStyledText', PAYLOAD, {'better': 'G', 'worse': 'W', 'normal': 'N', 'separator': 'S'})
    assert styled == ('<font color="G">RICHTIG 40/52 ▲2</font><font color="S"> · </font>'
                      '<font color="N">BELEGE 41/52</font><font color="S"> · </font>'
                      '<font color="W">VERALTET 5/20 ▲1</font><font color="S"> · </font>'
                      '<font color="G">ENTHALTUNG 8/8 ▲1</font>')


def test_no_delta_for_baseline_itself_other_suite_or_other_denominator():
    same_run = dict(PAYLOAD, baseline=dict(PAYLOAD['baseline'], run_id='r2'))
    other_suite = dict(PAYLOAD, baseline=dict(PAYLOAD['baseline'], suite_version='v0'))
    other_den = dict(PAYLOAD, baseline=dict(PAYLOAD['baseline'], metrics=dict(METRICS, correct={'num': 38, 'den': 51})))
    assert '▲' not in call('hindsightQualityText', same_run) and '▼' not in call('hindsightQualityText', same_run)
    assert '▲' not in call('hindsightQualityText', other_suite)
    assert call('hindsightQualityText', other_den).startswith('RICHTIG 40/52 · BELEGE')
    assert 'Ausgangsmessung' in call('hindsightQualityDetail', same_run)
    assert 'anderen Fragensatz' in call('hindsightQualityDetail', other_suite)
    newer_base = dict(PAYLOAD, baseline=dict(PAYLOAD['baseline'], finished_at='2027-02-01T05:00:00+01:00'))
    same_time = dict(PAYLOAD, baseline=dict(PAYLOAD['baseline'], finished_at=PAYLOAD['run']['finished_at']))
    for payload in (newer_base, same_time):
        text = call('hindsightQualityText', payload)
        assert '▲' not in text and '▼' not in text, text
        assert 'nicht älter als dieser Lauf' in call('hindsightQualityDetail', payload)


def test_detail_explains_every_value_without_artifacts():
    detail = call('hindsightQualityDetail', PAYLOAD)
    lines = detail.split('\n')
    assert lines[0] == 'Antwortqualität der Hindsight-Bank: Fragensatz hindsight-antwort-qa v1 (60 Fälle, Sollantworten Stand 2026-12-08).'
    assert lines[1] == 'Letzte erfolgreiche Prüfung: 01.01.2027 05:31 · Antwortmodell gpt-6.2-sol · Recall low · 2048 Tokens.'
    assert 'RICHTIG 40/52: vollständig richtige Antworten · Basis 38/52' in lines
    assert 'VERALTET 5/20: veralteter Stand als aktuell genannt, weniger ist besser · Basis 4/20' in lines
    assert 'Je Fall gegenüber Basis: 3 besser · 1 schlechter · Verbesserung belegt: nein (p = 0,625).' in lines
    assert 'Rauschen der Antwortgenerierung: 2 von 60 Fällen kippen bei identischem Kontext.' in lines
    for artifact in ('undefined', 'NaN', 'null', '%%', '[object'):
        assert artifact not in detail


def test_states_and_failed_later_attempt():
    assert call('hindsightQualityState', None) == ''
    assert call('hindsightQualityState', {'status': 'missing'}) == 'NOCH NICHT GEMESSEN'
    assert call('hindsightQualityState', {'status': 'invalid', 'reason': 'json'}) == 'KEINE DATEN'
    assert call('hindsightQualityState', {'status': 'ok'}) == 'KEINE DATEN'
    assert call('hindsightQualityState', PAYLOAD) == ''
    assert call('hindsightQualityStampText', PAYLOAD) == '01.01.2027 05:31'
    earlier_failure = dict(PAYLOAD, last_attempt={'at': '2026-12-31T05:30:00+01:00', 'status': 'failed'})
    assert call('hindsightQualityStampText', earlier_failure) == '01.01.2027 05:31'
    later_failure = dict(PAYLOAD, last_attempt={'at': '2027-02-01T05:30:00+01:00', 'status': 'failed'})
    assert call('hindsightQualityStampText', later_failure) == 'FEHLER 01.02.2027 05:30'
    assert 'fehlgeschlagen' in call('hindsightQualityDetail', later_failure)
    assert 'ungültig (json)' in call('hindsightQualityDetail', {'status': 'invalid', 'reason': 'json'})
