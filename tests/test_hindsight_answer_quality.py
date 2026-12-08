"""The HINDSIGHT QUALITÄT helper only reads and validates the benchmark summary."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).parents[1]
HELPER = ROOT / 'contents/code/hindsight_answer_quality.py'

VALID = {
    'schema': 'skybox.hindsight-answer-quality.v1',
    'suite': {'name': 'hindsight-antwort-qa', 'version': 'v1', 'cases': 60, 'as_of': '2026-12-08'},
    'run': {'id': '20261208T234100', 'started_at': '2026-12-08T23:20:00+01:00',
            'finished_at': '2026-12-08T23:41:07+01:00', 'answer_model': 'gpt-6.2-sol',
            'recall': 'low · 2048 Tokens · observation,world'},
    'metrics': {'correct': {'num': 38, 'den': 52}, 'evidence': {'num': 41, 'den': 52},
                'stale_as_current': {'num': 4, 'den': 20}, 'abstain_ok': {'num': 7, 'den': 8}},
    'baseline': {'run_id': '20261208T234100', 'finished_at': '2026-12-08T23:41:07+01:00', 'suite_version': 'v1',
                 'metrics': {'correct': {'num': 38, 'den': 52}, 'evidence': {'num': 41, 'den': 52},
                             'stale_as_current': {'num': 4, 'den': 20}, 'abstain_ok': {'num': 7, 'den': 8}}},
    'paired': {'better': 0, 'worse': 0, 'p_value': 1.0, 'improvement_proven': False},
    'noise': {'flips': 2, 'of': 60},
    'last_attempt': {'at': '2026-12-08T23:41:07+01:00', 'status': 'ok', 'reason': 'not displayed'},
    'cases': [{'question': 'must never be forwarded'}],
}


def run_helper(tmp_path, content=None, *, state='state', raw=None):
    env = dict(os.environ, HOME=str(tmp_path / 'home'), XDG_STATE_HOME=str(tmp_path / state) if state else '')
    target = tmp_path / 'state/skybox-live-monitor/hindsight-answer-quality.json'
    if content is not None or raw is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw if raw is not None else json.dumps(content, ensure_ascii=False).encode())
    run = subprocess.run([sys.executable, '-I', str(HELPER)], env=env, capture_output=True, text=True, timeout=10)
    assert run.returncode == 0, run.stderr
    lines = run.stdout.splitlines()
    assert len(lines) == 1, run.stdout
    return json.loads(lines[0])


def test_valid_summary_is_normalized_without_private_fields(tmp_path):
    result = run_helper(tmp_path, VALID)
    assert result['status'] == 'ok'
    assert result['metrics'] == VALID['metrics']
    assert result['run']['finished_at'] == '2026-12-08T23:41:07+01:00'
    assert result['baseline']['run_id'] == result['run']['id']
    assert result['paired'] == {'better': 0, 'worse': 0, 'p_value': 1.0, 'improvement_proven': False}
    assert result['last_attempt'] == {'at': '2026-12-08T23:41:07+01:00', 'status': 'ok'}
    assert 'cases' not in result and 'question' not in json.dumps(result)


def test_missing_summary_reports_missing_and_relative_xdg_is_ignored(tmp_path):
    assert run_helper(tmp_path) == {'status': 'missing'}
    # A relative XDG_STATE_HOME is invalid per spec: fall back to ~/.local/state.
    fallback = tmp_path / 'home/.local/state/skybox-live-monitor/hindsight-answer-quality.json'
    fallback.parent.mkdir(parents=True)
    fallback.write_text(json.dumps(VALID))
    env = dict(os.environ, HOME=str(tmp_path / 'home'), XDG_STATE_HOME='relative/state')
    out = subprocess.run([sys.executable, '-I', str(HELPER)], env=env, capture_output=True, text=True,
                         timeout=10, cwd=tmp_path)
    assert json.loads(out.stdout)['status'] == 'ok'


def mutate(path, value):
    data = copy.deepcopy(VALID)
    node = data
    for key in path[:-1]:
        node = node[key]
    if value is KeyError:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return data


@pytest.mark.parametrize('path,value,reason', [
    (('schema',), 'other.v1', 'schema'),
    (('metrics', 'correct', 'num'), 53, 'metrics.correct'),
    (('metrics', 'evidence', 'den'), 0, 'metrics.evidence'),
    (('metrics', 'abstain_ok', 'num'), True, 'metrics.abstain_ok'),
    (('metrics', 'stale_as_current'), KeyError, 'metrics.stale_as_current'),
    (('run', 'finished_at'), '2026-12-08T23:41:07', 'run.finished_at'),
    # JavaScript Date cannot parse a seconds offset: the row would lose its time and FEHLER state.
    (('run', 'finished_at'), '2026-12-08T23:41:07+01:00:30', 'run.finished_at'),
    (('run', 'answer_model'), '<b>x</b>', 'run.answer_model'),
    (('suite', 'version'), '', 'suite.version'),
    (('baseline', 'metrics', 'correct', 'den'), -1, 'baseline.metrics.correct'),
    (('paired', 'p_value'), 1.5, 'paired.p_value'),
    (('paired', 'improvement_proven'), 'yes', 'paired.improvement_proven'),
    (('noise', 'flips'), 61, 'noise'),
    (('last_attempt', 'status'), 'running', 'last_attempt.status'),
])
def test_malformed_summary_is_invalid_with_reason(tmp_path, path, value, reason):
    assert run_helper(tmp_path, mutate(path, value)) == {'status': 'invalid', 'reason': reason}


@pytest.mark.parametrize('raw,reason', [
    (b'{', 'json'),
    (b'\xff\xfe', 'json'),
    (b'{"schema": NaN}', 'number'),
    (b'[' * 30000 + b']' * 30000, 'json'),
    (b' ' * (64 * 1024 + 1), 'too_large'),
    (b'{"schema": ' + b'1' * 5000 + b'}', 'json'),
], ids=['truncated', 'bad-utf8', 'nan', 'deep-nesting', 'oversize', 'huge-int'])
def test_unparseable_summary_is_invalid(tmp_path, raw, reason):
    assert run_helper(tmp_path, raw=raw) == {'status': 'invalid', 'reason': reason}


def test_symlink_and_directory_are_not_followed(tmp_path):
    real = tmp_path / 'elsewhere.json'
    real.write_text(json.dumps(VALID))
    target = tmp_path / 'state/skybox-live-monitor/hindsight-answer-quality.json'
    target.parent.mkdir(parents=True)
    target.symlink_to(real)
    assert run_helper(tmp_path) == {'status': 'invalid', 'reason': 'unreadable'}
    target.unlink()
    target.mkdir()
    assert run_helper(tmp_path) == {'status': 'invalid', 'reason': 'not_a_file'}


def test_helper_is_local_and_read_only():
    source = HELPER.read_text()
    for forbidden in ('urllib', 'socket', 'http', 'subprocess', 'write_text', 'write_bytes', "'w'", 'O_WRONLY', 'O_RDWR'):
        assert forbidden not in source, forbidden
