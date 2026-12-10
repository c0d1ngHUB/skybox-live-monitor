"""Qwen control contracts: unit truth, safe handoff scripts and errors."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parents[1]
MODULE = REPO / "contents/code/qwen_control.py"


def load_helper():
    assert MODULE.is_file(), "The manual Qwen control helper is missing"
    spec = importlib.util.spec_from_file_location("qwen_control", MODULE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("load,active,health,want", [
    ("loaded", "inactive", None, "stopped"),
    ("loaded", "active", {"loaded": False}, "sleeping"),
    ("loaded", "active", {"loaded": True}, "running"),
    ("loaded", "active", None, "running"),
    ("loaded", "activating", None, "starting"),
    ("loaded", "deactivating", None, "stopping"),
    ("loaded", "failed", None, "failed"),
    ("not-found", "inactive", None, "unavailable"),
    ("loaded", "unexpected", None, "unknown"),
])
def test_status_uses_qwen4_server_not_the_persistent_gateway(monkeypatch, load, active, health, want):
    helper = load_helper()

    def capture(command, **kwargs):
        assert "qwen4-strata.service" in command
        assert "qwen38-gateway.service" not in command
        return subprocess.CompletedProcess(command, 0,
            f"LoadState={load}\nActiveState={active}\nSubState=dead\n", "")

    monkeypatch.setattr(helper.subprocess, "run", capture)
    monkeypatch.setattr(helper, "container_state", lambda: "running")
    monkeypatch.setattr(helper, "fetch_health", lambda: health)
    assert helper.qwen_status()["state"] == want


def test_status_failure_is_unknown_not_stopped(monkeypatch):
    helper = load_helper()
    monkeypatch.setattr(helper.subprocess, "run", lambda *a, **kw:
                        subprocess.CompletedProcess(a, 1, "", "No user bus"))
    assert helper.qwen_status()["state"] == "unknown"


PINNED_ID = "qwen4-35b-a3b-balanced"
PINNED_LABEL = "Qwen 4 35B A3B · Strata Balanced"


def pinned_status(monkeypatch, active, health):
    """qwen_status() with the unit, Docker and engine boundaries faked."""
    helper = load_helper()
    monkeypatch.setattr(helper.subprocess, "run", lambda command, **kw: subprocess.CompletedProcess(
        command, 0, f"LoadState=loaded\nActiveState={active}\nSubState=exited\n", ""))
    monkeypatch.setattr(helper, "container_state", lambda: "running")
    monkeypatch.setattr(helper, "fetch_health", lambda: health)
    return helper.qwen_status()


def test_the_pin_is_the_strata_balanced_build():
    helper = load_helper()
    assert helper.PINNED_MODEL_ID == PINNED_ID
    assert helper.PINNED_MODEL_LABEL == PINNED_LABEL
    assert not hasattr(helper, "PINNED_MODEL_FILE")


@pytest.mark.parametrize("active,want", [("inactive", "stopped"), ("active", "running"), ("failed", "failed")])
def test_tooltip_names_the_pinned_model_without_an_engine_to_confirm_it(monkeypatch, active, want):
    status = pinned_status(monkeypatch, active, None)
    assert status["state"] == want
    assert f"Modell: {PINNED_LABEL} ({PINNED_ID})" in status["detail"]
    assert "bestätigt" not in status["detail"] and "Abweichung" not in status["detail"]


@pytest.mark.parametrize("loaded,want", [(True, "running"), (False, "sleeping")])
def test_engine_reporting_the_pinned_id_is_confirmed(monkeypatch, loaded, want):
    health = {"loaded": loaded, "model": PINNED_ID}
    status = pinned_status(monkeypatch, "active", health)
    assert status["state"] == want
    assert f"Modell: {PINNED_LABEL} ({PINNED_ID}) ✓ bestätigt" in status["detail"]
    assert "Abweichung" not in status["detail"]


def test_a_different_served_model_is_flagged_but_the_button_can_still_stop_it(monkeypatch):
    health = {"loaded": True, "model": "qwen4-35b-a3b-fast"}
    status = pinned_status(monkeypatch, "active", health)
    assert status["state"] == "running"  # state untouched: Stop must stay available
    assert "Abweichung" in status["detail"]
    assert "qwen4-35b-a3b-fast" in status["detail"] and PINNED_ID in status["detail"]
    assert "bestätigt" not in status["detail"]


@pytest.mark.parametrize("health", [None, {}, {"model": ""}, {"model": 7}, {"model": None}])
def test_missing_or_non_string_served_model_is_unknown_not_drift(monkeypatch, health):
    status = pinned_status(monkeypatch, "active", health)
    assert "Abweichung" not in status["detail"] and "bestätigt" not in status["detail"]
    assert PINNED_LABEL in status["detail"]


@pytest.mark.parametrize("health,want", [
    (None, "running"),
    ({}, "running"),
    ({"loaded": False}, "sleeping"),
    ({"loaded": True}, "running"),
    ({"loaded": "false"}, "running"),
    ({"loaded": 0}, "running"),
    ({"loaded": None}, "running"),
])
def test_only_the_exact_boolean_false_marks_a_running_server_as_sleeping(monkeypatch, health, want):
    assert pinned_status(monkeypatch, "active", health)["state"] == want


def test_unloaded_model_is_sleeping_with_an_idle_note(monkeypatch):
    status = pinned_status(monkeypatch, "active", {"loaded": False})
    assert status["state"] == "sleeping"
    assert "Qwen ist eingeschaltet und entladen (Leerlauf); die nächste Anfrage lädt das Modell." in status["detail"]


def test_unreachable_health_api_keeps_running_with_a_probe_note(monkeypatch):
    status = pinned_status(monkeypatch, "active", None)
    assert status["state"] == "running"
    assert "Qwen-Dienst ist aktiv; Modell-API noch nicht erreichbar." in status["detail"]


def test_the_button_no_longer_targets_qwen38():
    forbidden = ("qwen38-ninfer", "qwen38-start", "qwen38-stop", "11437", "/props", "Qwen 3.8", "QWEN 3.8")
    for relative in ("contents/code/qwen_control.py", "contents/ui/QwenControl.qml"):
        text = (REPO / relative).read_text()
        for stale in forbidden:
            assert stale not in text, f"{relative} still contains {stale!r}"
    assert "QWEN 4" in (REPO / "contents/ui/QwenControl.qml").read_text()


@pytest.fixture
def scripts(tmp_path, monkeypatch):
    home = tmp_path / "home with spaces"
    directory = home / ".local/bin"
    directory.mkdir(parents=True)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    fake_bin=tmp_path/'bin';fake_bin.mkdir()
    ctl=fake_bin/'systemctl'
    # Unit queries fail closed unless a test patches the readers it exercises.
    ctl.write_text(f'#!{sys.executable}\nimport sys\nsys.exit(1)\n')
    ctl.chmod(0o755)
    import os
    monkeypatch.setenv('PATH',str(fake_bin)+os.pathsep+os.environ['PATH'])
    state = tmp_path / "state"
    calls = tmp_path / "calls"
    state.write_text("stopped")
    for action, target in [("start", "running"), ("stop", "stopped")]:
        script = directory / f"qwen4-{action}"
        script.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                          f"with Path({str(calls)!r}).open('a') as stream: stream.write({action!r}+'\\n')\n"
                          f"Path({str(state)!r}).write_text({target!r})\n")
        script.chmod(0o755)
    return directory, state, calls


@pytest.mark.parametrize("action,initial,want", [("start", "stopped", "running"),
                                                 ("stop", "running", "stopped")])
def test_actions_execute_existing_handoff_script_and_read_back_real_result(scripts, monkeypatch, action, initial, want):
    directory, state, calls = scripts
    state.write_text(initial)
    helper = load_helper()
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": state.read_text(), "detail": ""})
    result = helper.run_action(action)
    assert result["ok"] is True
    assert result["state"] == want
    assert calls.read_text().splitlines() == [action]


def test_failed_script_is_reported_even_if_server_changed_state(scripts, monkeypatch):
    directory, state, calls = scripts
    script = directory / "qwen4-start"
    script.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                      f"Path({str(state)!r}).write_text('running')\n"
                      "import sys\nsys.stderr.write('gateway did not start\\n')\nsys.exit(7)\n")
    helper = load_helper()
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": state.read_text(), "detail": ""})
    result = helper.run_action("start")
    assert result["ok"] is False
    assert result["state"] == "running"
    assert "7" in result["error"]
    assert "qwen4-start" in result["error"]
    assert "gateway did not start" in result["error"]


def test_successful_script_without_expected_service_state_is_not_success(scripts, monkeypatch):
    directory, state, calls = scripts
    helper = load_helper()
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": "stopped", "detail": ""})
    assert helper.run_action("start")["ok"] is False


def test_missing_script_is_a_visible_error(scripts, monkeypatch):
    directory, state, calls = scripts
    (directory / "qwen4-start").unlink()
    helper = load_helper()
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": "stopped", "detail": ""})
    result = helper.run_action("start")
    assert result["ok"] is False
    assert "qwen4-start" in result["error"]
    assert not calls.exists()


def test_timeout_is_reported_without_claiming_qwen_is_off(scripts, monkeypatch):
    directory, state, calls = scripts
    (directory / "qwen4-stop").write_text(f"#!{sys.executable}\nimport time\ntime.sleep(2)\n")
    helper = timed_helper(scripts, monkeypatch)
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": "running", "detail": ""})
    result = helper.run_action("stop")
    assert result["ok"] is False
    assert result["state"] == "unknown"
    assert "Wiederherstellung" in result["error"]


def test_untrusted_action_cannot_become_a_shell_command(scripts, monkeypatch):
    directory, state, calls = scripts
    helper = load_helper()
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": "stopped", "detail": ""})
    result = helper.run_action("start; touch injected")
    assert result["ok"] is False
    assert not calls.exists()


def test_parallel_widget_actions_are_rejected_without_running_a_second_script(scripts, monkeypatch):
    import fcntl
    import os
    directory, state, calls = scripts
    helper = load_helper()
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": "stopped", "detail": ""})
    with (Path(os.environ["XDG_RUNTIME_DIR"]) / "skybox-qwen-control.lock").open("w") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = helper.run_action("start")
    assert result["ok"] is False
    assert result["error"]
    assert not calls.exists()


def test_status_cli_emits_json_without_starting_qwen(scripts, tmp_path):
    assert MODULE.is_file(), "The manual Qwen control helper is missing"
    directory, state, calls = scripts
    systemctl = tmp_path / "systemctl"
    systemctl.write_text(f"#!{sys.executable}\nprint('LoadState=loaded\\nActiveState=inactive\\nSubState=dead')\n")
    systemctl.chmod(0o755)
    import os
    result = subprocess.run([sys.executable, str(MODULE), "status", "--request-id", "8"],
                            env={**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"]},
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["state"] == "stopped"
    assert not calls.exists()


def timed_helper(scripts, monkeypatch):
    directory, state, calls = scripts
    helper = load_helper()
    monkeypatch.setattr(helper, "CONTROL_TIMEOUT", 0.15)
    monkeypatch.setattr(helper, "TERMINATE_GRACE", 0.1, raising=False)
    monkeypatch.setattr(helper, "RECOVERY_TIMEOUT", 0.5, raising=False)
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": state.read_text(), "detail": ""})
    # External systemd/docker verification is isolated; scripts and processes are real.
    monkeypatch.setattr(helper, "handoff_settled", lambda: state.read_text() == "stopped", raising=False)
    return helper


def test_explicit_unsettled_cleanup_preserves_barrier_and_blocks_next_dispatch(scripts, monkeypatch):
    directory,state,calls=scripts
    (directory/'qwen4-stop').write_text(f'#!{sys.executable}\nimport sys\nsys.stderr.write("container still present\\n");sys.exit(75)\n')
    helper=timed_helper(scripts,monkeypatch)
    first=helper.run_action('stop')
    assert first['state']=='unknown'
    assert helper.recovery_barrier().is_file()
    second=helper.run_action('start')
    assert second['ok'] is False
    assert not calls.exists(), 'A fresh start must not bypass explicitly failed cleanup'


def test_ordinary_existing_session_error_does_not_schedule_cancellation(scripts, monkeypatch):
    directory,state,calls=scripts
    state.write_text('running')
    (directory/'qwen4-start').write_text(f'#!{sys.executable}\nimport sys\nsys.exit(7)\n')
    helper=timed_helper(scripts,monkeypatch)
    result=helper.run_action('start')
    assert result['ok'] is False and result['state']=='running'
    assert not helper.recovery_barrier().exists()
    assert not calls.exists()


def test_start_dispatches_without_any_backend_snapshot(scripts, monkeypatch):
    """Hindsight runs on Ollama Cloud: no local backend state gates a Qwen start."""
    directory, state, calls = scripts
    helper = load_helper()
    assert not hasattr(helper, "prior_backend_active")
    monkeypatch.setattr(helper, "qwen_status", lambda: {"state": state.read_text(), "detail": ""})
    result = helper.run_action("start")
    assert result["ok"] is True and result["state"] == "running"
    assert calls.read_text().splitlines() == ["start"]
    assert not helper.recovery_barrier().exists()


def test_timed_out_descendant_cannot_finish_after_next_operation(scripts, monkeypatch, tmp_path):
    """Killing only the script leader lets an old action mutate the next action."""
    import time
    directory, state, calls = scripts
    late = tmp_path / "late"
    child = ("import signal,time; from pathlib import Path; "
             "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(.8); "
             f"Path({str(late)!r}).write_text('old start finished')")
    (directory / "qwen4-start").write_text(
        f"#!{sys.executable}\nimport subprocess,time,sys\n"
        f"subprocess.Popen([sys.executable, '-c', {child!r}], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "time.sleep(2)\n")
    helper = timed_helper(scripts, monkeypatch)
    first = helper.run_action("start")
    second = helper.run_action("stop")
    time.sleep(.85)
    assert not late.exists(), "Timed-out start child survived into the next operation"
    assert first["ok"] is False
    assert second["ok"] is True
    assert calls.read_text().splitlines() == ["stop", "stop"]


def test_timeout_reconciliation_keeps_lock_until_stop_finishes(scripts, monkeypatch, tmp_path):
    """A second caller must not dispatch while rollback is still in flight."""
    from concurrent.futures import ThreadPoolExecutor
    import time
    directory, state, calls = scripts
    entered = tmp_path / "recovery-entered"
    (directory / "qwen4-start").write_text(f"#!{sys.executable}\nimport time\ntime.sleep(2)\n")
    (directory / "qwen4-stop").write_text(
        f"#!{sys.executable}\nimport time\nfrom pathlib import Path\n"
        f"Path({str(entered)!r}).touch()\ntime.sleep(.3)\n"
        f"Path({str(state)!r}).write_text('stopped')\n")
    helper = timed_helper(scripts, monkeypatch)
    with ThreadPoolExecutor() as executor:
        first = executor.submit(helper.run_action, "start")
        deadline = time.monotonic() + 1.5
        while not entered.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        assert entered.exists(), "Timeout did not run the existing stop handoff"
        second = helper.run_action("start")
        assert second["ok"] is False
        assert "bereits" in second["error"]
        assert first.result(timeout=2)["ok"] is False


@pytest.mark.parametrize("stop_body", ["import sys\nsys.exit(7)\n", None])
def test_failed_cleanup_persists_barrier_and_blocks_next_start_until_reconciled(scripts, monkeypatch, stop_body):
    """Lock release after uncertain systemd cleanup must not permit another start."""
    import os
    directory, state, calls = scripts
    (directory / "qwen4-start").write_text(f"#!{sys.executable}\nimport time\ntime.sleep(2)\n")
    (directory / "qwen4-stop").write_text(
        f"#!{sys.executable}\n{stop_body}" if stop_body else "#!/missing-skybox-stop-interpreter\n")
    helper = timed_helper(scripts, monkeypatch)
    first = helper.run_action("start")
    barrier = Path(os.environ["XDG_RUNTIME_DIR"]) / "skybox-qwen-control.recovery.json"
    assert barrier.is_file(), "Unsettled operation must survive the controller process"
    assert first["state"] == "unknown", "Unsettled cleanup must not look safely off"
    # A fresh helper models another widget request/process after the timeout.
    fresh = timed_helper(scripts, monkeypatch)
    second = fresh.run_action("start")
    assert second["ok"] is False
    assert "Wiederherstellung" in second["error"]
    assert not calls.exists()
    # Successful reconciliation removes the barrier before dispatching the request.
    (directory / "qwen4-stop").write_text(
        f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(state)!r}).write_text('stopped')\n")
    (directory / "qwen4-start").write_text(
        f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(state)!r}).write_text('running')\n")
    assert fresh.run_action("start")["ok"] is True
    assert not barrier.exists()


def test_pending_systemd_job_keeps_recovery_barrier(scripts, monkeypatch):
    """Inactive-looking state is insufficient while a queued start may still run."""
    import os
    directory, state, calls = scripts
    (directory / "qwen4-start").write_text(f"#!{sys.executable}\nimport time\ntime.sleep(2)\n")
    helper = timed_helper(scripts, monkeypatch)
    monkeypatch.setattr(helper, "handoff_settled", lambda: False)
    first = helper.run_action("start")
    second = helper.run_action("start")
    assert first["ok"] is False and second["ok"] is False
    assert first["state"] == "unknown"
    assert (Path(os.environ["XDG_RUNTIME_DIR"]) / "skybox-qwen-control.recovery.json").exists()


@pytest.mark.parametrize("job,active,container,expected", [
    ("", "inactive", "", True),
    ("0", "failed", "", True),
    ("0", "inactive", "created", False),
    ("0", "inactive", "exited", False),
    ("73", "inactive", "", False),
    ("0", "activating", "", False),
    ("0", "inactive", "running", False),
    ("0", "inactive", None, False),
    (None, "inactive", "", False),
])
def test_reconciliation_requires_settled_unit_job_and_container(monkeypatch, job, active, container, expected):
    helper = load_helper()
    def systemctl(command, **kwargs):
        assert command[:4] == ["systemctl", "--user", "show", "qwen4-strata.service"]
        fields = f"LoadState=loaded\nActiveState={active}\n"
        if job is not None:
            fields += f"Job={job}\n"
        return subprocess.CompletedProcess(command, 0, fields, "")
    monkeypatch.setattr(helper.subprocess, "run", systemctl)
    monkeypatch.setattr(helper, "container_state", lambda: container)
    assert helper.handoff_settled() is expected


def test_status_reports_recovery_barrier_read_only(scripts, monkeypatch):
    import os
    directory, state, calls = scripts
    barrier = Path(os.environ["XDG_RUNTIME_DIR"]) / "skybox-qwen-control.recovery.json"
    content = '{"processes_settled":true}'
    barrier.write_text(content)
    helper = load_helper()
    monkeypatch.setattr(helper.subprocess, "run", lambda *a, **kw:
                        subprocess.CompletedProcess(a, 0, "LoadState=loaded\nActiveState=inactive\nSubState=dead\n", ""))
    status = helper.qwen_status()
    assert status["state"] == "failed"
    assert "Wiederherstellung" in status["detail"]
    assert barrier.read_text() == content
    assert not calls.exists()


@pytest.mark.parametrize("content", ['[]', '{"processes_settled":false}', 'broken json'])
def test_unidentified_or_invalid_barrier_refuses_action_without_dispatch(scripts, monkeypatch, content):
    import os
    directory, state, calls = scripts
    barrier = Path(os.environ["XDG_RUNTIME_DIR"]) / "skybox-qwen-control.recovery.json"
    barrier.write_text(content)
    helper = timed_helper(scripts, monkeypatch)
    result = helper.run_action("start")
    assert result["ok"] is False
    assert result["state"] == "unknown"
    assert "Wiederherstellung" in result["error"]
    assert barrier.read_text() == content
    assert not calls.exists()


def test_failed_exec_does_not_leave_unrecoverable_barrier(scripts, monkeypatch):
    import os
    directory, state, calls = scripts
    script = directory / "qwen4-start"
    script.write_text('#!/missing-skybox-test-interpreter\n')
    helper = timed_helper(scripts, monkeypatch)
    result = helper.run_action("start")
    assert result["ok"] is False
    barrier = Path(os.environ["XDG_RUNTIME_DIR"]) / "skybox-qwen-control.recovery.json"
    assert not barrier.exists(), "Failed exec never launched an operation to recover"
    assert "ausgeführt" in result["error"]
    script.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(state)!r}).write_text('running')\n")
    assert helper.run_action("start")["ok"] is True
