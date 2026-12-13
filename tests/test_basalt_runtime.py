"""Exercise the shipped Qwen 4 scripts without touching systemd or the network."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

RUNTIME = Path(__file__).resolve().parents[1] / 'runtime'


@pytest.fixture
def invoke(tmp_path):
    # Isolated PATH: no fallback to the host's systemctl, even on a typo.
    for tool in ('bash', 'python3'):
        (tmp_path / tool).symlink_to('/bin/bash' if tool == 'bash' else sys.executable)
    ctl = tmp_path / 'systemctl'
    ctl.write_text('''#!/bin/bash
printf '%s\\n' "$*" >> calls
[[ $1 == --user ]] || exit 64
case "$2" in
    start|stop) exit "$RESULT" ;;
    is-active) [[ ! -e slept ]] ;;
    show) case "$5" in
        ActiveState) echo "$STATE" ;;
        MainPID) echo "$PID" ;;
        *) exit 64 ;;
    esac ;;
    *) exit 64 ;;
esac
''')
    ctl.chmod(0o700)
    sleep = tmp_path / 'sleep'
    sleep.write_text('#!/bin/bash\n: > slept\n')
    sleep.chmod(0o700)
    # Run the real inline Python readiness check against an in-memory reply.
    (tmp_path / 'http').mkdir()
    (tmp_path / 'http/__init__.py').touch()
    (tmp_path / 'http/client.py').write_text('''
import io, json, os
class HTTPException(Exception): pass
class HTTPConnection:
    def __init__(self, host, port, timeout):
        assert (host, port) == ('127.0.0.1', 11444)
    def request(self, method, path):
        assert (method, path) == ('GET', '/health')
    def getresponse(self):
        data = dict(service='basalt', model=os.environ['MODEL'], status='ok',
                    loading=os.environ['LOADING'] == 'yes')
        reply = io.StringIO(json.dumps(data))
        reply.status = 200
        return reply
''')

    def run(action, *args, **settings):
        env = dict(PATH=str(tmp_path), PYTHONPATH=str(tmp_path), RESULT='0', STATE='inactive',
                   PID='0', MODEL='qwen4-sc117-basalt', LOADING='no')
        env.update(settings)
        result = subprocess.run([RUNTIME / ('qwen4-' + action), *args], env=env, cwd=tmp_path,
                                capture_output=True, text=True, timeout=5)
        calls = tmp_path / 'calls'
        return result, calls.read_text().splitlines() if calls.exists() else []
    return run


@pytest.mark.parametrize('settings,code', [({}, 0), ({'LOADING': 'yes'}, 1), ({'MODEL': 'other'}, 1)])
def test_start_requires_ready_pinned_model(invoke, settings, code):
    result, calls = invoke('start', **settings)
    assert result.returncode == code, result.stderr
    probe = '--user is-active --quiet qwen4-basalt.service'
    assert calls == ['--user start qwen4-basalt.service', probe] + ([probe] if code else [])
    assert 'Traceback' not in result.stderr


@pytest.mark.parametrize('settings,code', [({}, 0), ({'RESULT': '1'}, 75), ({'STATE': 'active'}, 75),
                                           ({'PID': '17'}, 75)])
def test_stop_requires_inactive_and_no_pid(invoke, settings, code):
    result, calls = invoke('stop', **settings)
    assert result.returncode == code, result.stderr
    expected = ['--user stop qwen4-basalt.service',
                '--user show qwen4-basalt.service -p ActiveState --value',
                '--user show qwen4-basalt.service -p MainPID --value']
    assert calls == expected[:1 if 'RESULT' in settings else 2 if 'STATE' in settings else 3]


@pytest.mark.parametrize('action', ['start', 'stop'])
def test_rejects_arguments_before_systemctl(invoke, action):
    result, calls = invoke(action, 'unexpected')
    assert result.returncode == 64 and not calls
