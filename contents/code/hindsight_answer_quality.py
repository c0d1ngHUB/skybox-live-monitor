#!/usr/bin/env python3
"""Read the latest Hindsight answer-quality summary for the HINDSIGHT QUALITÄT row.

The answer-quality benchmark runs outside the widget (scheduled or after a
change) and leaves one summary file. This helper only reads and validates that
local file and prints one compact JSON object: no network, no writes, no test
questions. A missing file is ``status: missing``; anything malformed is
``status: invalid`` with a short reason. It always prints JSON and exits 0.
"""
import json
import math
import os
import re
import stat
from datetime import datetime
from pathlib import Path

SCHEMA = 'skybox.hindsight-answer-quality.v1'
FILE_NAME = 'hindsight-answer-quality.json'
MAX_BYTES = 64 * 1024
MAX_COUNT = 100000
METRICS = ('correct', 'evidence', 'stale_as_current', 'abstain_ok')
LABEL = re.compile(r'[A-Za-z0-9ÄÖÜäöüß ._:,;/+()·-]{1,80}')


class Invalid(ValueError):
    """Reason code for a summary that must not be displayed."""


def summary_path(env=None):
    env = os.environ if env is None else env
    base = env.get('XDG_STATE_HOME', '')
    # XDG: a relative value is invalid and must be ignored.
    root = Path(base) if base.startswith('/') else Path.home() / '.local/state'
    return root / 'skybox-live-monitor' / FILE_NAME


def _reject_constant(name):
    raise Invalid('number')


def read_summary(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Invalid('not_a_file')
        handle = os.fdopen(fd, 'rb')
    except BaseException:
        os.close(fd)
        raise
    with handle:
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise Invalid('too_large')
    try:
        return json.loads(data.decode('utf-8'), parse_constant=_reject_constant)
    except Invalid:
        raise
    except (ValueError, RecursionError) as error:  # incl. JSONDecodeError, bad UTF-8, int too long
        raise Invalid('json') from error


def _obj(value, field):
    if not isinstance(value, dict):
        raise Invalid(field)
    return value


def _label(value, field):
    if not isinstance(value, str) or not LABEL.fullmatch(value):
        raise Invalid(field)
    return value


def _count(value, field):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_COUNT:
        raise Invalid(field)
    return value


def _stamp(value, field):
    if not isinstance(value, str) or len(value) > 40:
        raise Invalid(field)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as error:
        raise Invalid(field) from error
    offset = moment.utcoffset()
    # JavaScript Date only parses whole-minute offsets (±HH:mm); anything else would show no time.
    if offset is None or offset.total_seconds() % 60:
        raise Invalid(field)
    return moment.isoformat(timespec='seconds')


def _fraction(value, field):
    value = _obj(value, field)
    num, den = _count(value.get('num'), field), _count(value.get('den'), field)
    if den < 1 or num > den:
        raise Invalid(field)
    return {'num': num, 'den': den}


def _metrics(value, field):
    value = _obj(value, field)
    return {key: _fraction(value.get(key), f'{field}.{key}') for key in METRICS}


def normalize(raw):
    raw = _obj(raw, 'summary')
    if raw.get('schema') != SCHEMA:
        raise Invalid('schema')
    suite, run = _obj(raw.get('suite'), 'suite'), _obj(raw.get('run'), 'run')
    out = {
        'status': 'ok',
        'suite': {'name': _label(suite.get('name'), 'suite.name'),
                  'version': _label(suite.get('version'), 'suite.version'),
                  'cases': _count(suite.get('cases'), 'suite.cases'),
                  'as_of': _label(suite.get('as_of'), 'suite.as_of')},
        'run': {'id': _label(run.get('id'), 'run.id'),
                'started_at': _stamp(run.get('started_at'), 'run.started_at'),
                'finished_at': _stamp(run.get('finished_at'), 'run.finished_at'),
                'answer_model': _label(run.get('answer_model'), 'run.answer_model'),
                'recall': _label(run.get('recall'), 'run.recall')},
        'metrics': _metrics(raw.get('metrics'), 'metrics'),
    }
    if raw.get('baseline') is not None:
        base = _obj(raw['baseline'], 'baseline')
        out['baseline'] = {'run_id': _label(base.get('run_id'), 'baseline.run_id'),
                           'finished_at': _stamp(base.get('finished_at'), 'baseline.finished_at'),
                           'suite_version': _label(base.get('suite_version'), 'baseline.suite_version'),
                           'metrics': _metrics(base.get('metrics'), 'baseline.metrics')}
    if raw.get('paired') is not None:
        paired = _obj(raw['paired'], 'paired')
        p_value = paired.get('p_value')
        if isinstance(p_value, bool) or not isinstance(p_value, (int, float)) \
                or not math.isfinite(p_value) or not 0 <= p_value <= 1:
            raise Invalid('paired.p_value')
        proven = paired.get('improvement_proven')
        if not isinstance(proven, bool):
            raise Invalid('paired.improvement_proven')
        out['paired'] = {'better': _count(paired.get('better'), 'paired.better'),
                         'worse': _count(paired.get('worse'), 'paired.worse'),
                         'p_value': round(float(p_value), 4), 'improvement_proven': proven}
    if raw.get('noise') is not None:
        noise = _obj(raw['noise'], 'noise')
        flips, of = _count(noise.get('flips'), 'noise.flips'), _count(noise.get('of'), 'noise.of')
        if of < 1 or flips > of:
            raise Invalid('noise')
        out['noise'] = {'flips': flips, 'of': of}
    if raw.get('last_attempt') is not None:
        attempt = _obj(raw['last_attempt'], 'last_attempt')
        if attempt.get('status') not in ('ok', 'failed'):
            raise Invalid('last_attempt.status')
        out['last_attempt'] = {'at': _stamp(attempt.get('at'), 'last_attempt.at'), 'status': attempt['status']}
    return out


def main(env=None):
    try:
        result = normalize(read_summary(summary_path(env)))
    except FileNotFoundError:
        result = {'status': 'missing'}
    except Invalid as error:
        result = {'status': 'invalid', 'reason': str(error)}
    except OSError:
        result = {'status': 'invalid', 'reason': 'unreadable'}
    print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))


if __name__ == '__main__':
    try:
        main()
    except Exception:  # noqa: BLE001 - the row must always receive JSON
        print(json.dumps({'status': 'invalid', 'reason': 'internal_error'}))
