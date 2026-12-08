import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

HELPER = Path(__file__).parents[1] / 'contents/code/hindsight_quality.py'


def load_helper():
    spec = importlib.util.spec_from_file_location('skybox_hindsight_quality', HELPER)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize('bad_status', [None, 503, 307])
def test_fresh_read_only_samples_count_all_parts_and_fail_on_request_error(bad_status):
    observed = []

    class Fixture(BaseHTTPRequestHandler):
        def do_GET(self):
            observed.append(('GET', self.path))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"api_version":"fixture"}')

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers['content-length'])))
            observed.append(('POST', self.path, data['query']))
            incomplete = data['query'] == 'second'
            self.send_response(bad_status if incomplete and bad_status else 200)
            if incomplete and bad_status == 307:
                self.send_header('Location', '/unexpected')
            self.end_headers()
            values = ['Alpha'] if incomplete else ['Alpha', 'BETA']
            self.wfile.write(json.dumps({'results': [{'text': x} for x in values]}).encode())

    with ThreadingHTTPServer(('127.0.0.1', 0), Fixture) as srv:
        t = Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base = f'http://127.0.0.1:{srv.server_port}'
        suite = {'version': 'unit-v1', 'cases': [
            {'query': 'first', 'parts': [['Alpha'], ['beta']]},
            {'query': 'second', 'parts': [['Alpha'], ['beta']]},
        ]}
        try:
            h = load_helper()
            if bad_status:
                with pytest.raises(OSError):
                    h.measure(suite, base)
            else:
                r = h.measure(suite, base)
                assert (r['hits'], r['total'], r['suite'], r['api_version']) == (1, 2, 'unit-v1', 'fixture')
                assert r['checked_at']
        finally:
            srv.shutdown()
    assert observed == [('GET', '/version'), ('POST', '/v1/default/banks/hermes/memories/recall', 'first'),
                        ('POST', '/v1/default/banks/hermes/memories/recall', 'second')]


def test_no_overlapping_check_or_unconfigured_measurement(tmp_path):
    h = load_helper()
    assert h.run(tmp_path / 'missing.json', tmp_path / 'lock')['status'] == 'unconfigured'
    with h.lock_for_check(tmp_path / 'lock'):
        assert h.run(tmp_path / 'missing.json', tmp_path / 'lock')['status'] == 'busy'
