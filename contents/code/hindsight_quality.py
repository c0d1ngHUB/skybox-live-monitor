#!/usr/bin/env python3
"""Run the manually triggered, local Hindsight retrieval regression.

No Retain, Reflect, configuration writes or assistant calls. Only aggregate
scores leave this process; local test queries and matched texts are not printed.
"""
import fcntl
import json
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

BASE = 'http://127.0.0.1:9177'
RECALL = '/v1/default/banks/hermes/memories/recall'
SETTINGS = {'budget': 'low', 'types': ['observation', 'world'], 'max_tokens': 2048,
            'min_scores': {'final': 0.005}}
TOP = 5
LIMIT = 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@contextmanager
def lock_for_check(lock):
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def measure(suite, base=BASE):
    if not isinstance(suite, dict) or not re.fullmatch(r'[A-Za-z0-9._-]{1,48}', suite.get('version', '')):
        raise ValueError('suite')
    cases = suite.get('cases')
    if not isinstance(cases, list) or not 1 <= len(cases) <= 32:
        raise ValueError('cases')
    prepared = []
    for case in cases:
        query, parts = case['query'], case['parts']
        if not isinstance(query, str) or not query.strip() or len(query) > 1024:
            raise ValueError('query')
        if not isinstance(parts, list) or not 1 <= len(parts) <= 8:
            raise ValueError('parts')
        if any(not isinstance(group, list) or not 1 <= len(group) <= 8 or
               any(not isinstance(pattern, str) or not 1 <= len(pattern) <= 256 for pattern in group)
               for group in parts):
            raise ValueError('patterns')
        prepared.append((query, [[re.compile(pattern, re.I) for pattern in group] for group in parts]))
    if len({query for query, _ in prepared}) != len(prepared):
        raise ValueError('duplicate query')

    opener = build_opener(ProxyHandler({}), NoRedirect())
    deadline = time.monotonic() + 55

    def request(path, data=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('check deadline')
        req = Request(base + path, data=None if data is None else json.dumps(data).encode(),
                      headers={'Content-Type': 'application/json'})
        with opener.open(req, timeout=min(remaining, 6)) as response:
            raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError('response size')
        return json.loads(raw)

    api_version = request('/version')['api_version']
    if not isinstance(api_version, str) or not re.fullmatch(r'[A-Za-z0-9.+_-]{1,36}', api_version):
        raise ValueError('api version')
    hits = 0
    for query, parts in prepared:
        entries = request(RECALL, dict(SETTINGS, query=query))['results']
        if not isinstance(entries, list):
            raise ValueError('results')
        texts = [row['text'].translate({0x2011: '-', 0x2010: '-', 0xA0: ' ', 0x202F: ' '})
                 for row in entries[:TOP]]
        hits += all(any(all(pattern.search(text) for pattern in group) for text in texts) for group in parts)
    fingerprint = sha256(json.dumps({'suite': suite, 'settings': SETTINGS, 'top': TOP}, sort_keys=True).encode()).hexdigest()
    return {'status': 'ok', 'hits': hits, 'total': len(prepared), 'suite': suite['version'],
            'fingerprint': fingerprint, 'api_version': api_version,
            'checked_at': datetime.now().astimezone().isoformat(timespec='seconds')}


def run(suite_path, lock_path):
    try:
        with lock_for_check(lock_path):
            try:
                with suite_path.open('rb') as f:
                    body = f.read(65537)
            except FileNotFoundError:
                return {'status': 'unconfigured'}
            if len(body) > 65536:
                return {'status': 'suite_error'}
            try:
                return measure(json.loads(body))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, re.error):
                return {'status': 'error'}
    except BlockingIOError:
        return {'status': 'busy'}
    except OSError:
        return {'status': 'error'}


if __name__ == '__main__':
    config = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    runtime = Path(os.environ.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    print(json.dumps(run(config / 'skybox-live-monitor/hindsight-quality.json', runtime / 'skybox-hindsight-quality.lock')))
