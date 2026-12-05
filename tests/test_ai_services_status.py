#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import importlib.util
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, cast
import sys
import threading

import pytest

MODULE = Path(__file__).parents[1] / "contents/code/ai_services_status.py"
spec = importlib.util.spec_from_file_location("ai_services_status", MODULE)
assert spec and spec.loader
ai = cast(Any, importlib.util.module_from_spec(spec))
sys.modules[spec.name] = ai
spec.loader.exec_module(ai)


def test_fetch_json_bypasses_proxy_environment(monkeypatch):
    target_requests: list[str] = []
    proxy_requests: list[str] = []

    class TargetHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            target_requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"healthy"}')

        def log_message(self, format: str, *args: object) -> None:
            pass

    class ProxyHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            proxy_requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"proxy"}')

        def log_message(self, format: str, *args: object) -> None:
            pass

    target = HTTPServer(("127.0.0.1", 0), TargetHandler)
    proxy = HTTPServer(("127.0.0.1", 0), ProxyHandler)
    target_thread = threading.Thread(target=target.serve_forever, daemon=True)
    proxy_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
    target_thread.start()
    proxy_thread.start()
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{proxy.server_port}")
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{proxy.server_port}")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")
    try:
        result = ai.fetch_json(f"http://127.0.0.1:{target.server_port}/health")
    finally:
        target.shutdown()
        proxy.shutdown()
        target.server_close()
        proxy.server_close()

    assert result == {"status": "healthy"}
    assert target_requests == ["/health"]
    assert proxy_requests == []


def test_hindsight_status_accepts_live_healthy_payload():
    original = ai.fetch_json
    ai.fetch_json = lambda url: {"status": "healthy", "database": "connected"} if url.endswith("/health") else None
    try:
        status = ai.hindsight_status()
    finally:
        ai.fetch_json = original
    assert status.state == "healthy"


def test_gateway_status_maps_inactive_to_down(monkeypatch):
    import subprocess
    monkeypatch.setattr(ai.subprocess, "run", lambda command, **kwargs:
                        subprocess.CompletedProcess(command, 3, "inactive", ""))
    status = ai.hermes_gateway_status()
    assert status.state == "down"


def test_fetch_json_does_not_follow_redirects():
    requested = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requested.append(self.path)
            if self.path == "/health":
                self.send_response(302)
                self.send_header("Location", "/redirected")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"status":"healthy"}')

        def log_message(self, format, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = ai.fetch_json(f"http://127.0.0.1:{server.server_port}/health")
        finally:
            server.shutdown()
            thread.join()

    assert result is None
    assert requested == ["/health"]


def _queue(monkeypatch, value=None, reason=None):
    """Replace the database read with a fixed answer; returns what was sent."""
    sent = []

    def query(statement, variables, timeout, conn=None):
        sent.append((statement, dict(variables)))
        return value, reason
    monkeypatch.setattr(ai.hindsight_db, "query_json", query)
    return sent


def _answer(pending: int, progress: list) -> dict:
    return {"pending": pending, "processing": len(progress), "progress": progress}


@pytest.mark.parametrize("answer,expected", [
    # Idle: no running job means no progress either.
    (_answer(0, []), {"processing": 0, "pending": 0, "done": None, "total": None}),
    # Running jobs report live worker progress; the sums become the bar.
    (_answer(4, [{"processed": 8, "total": 24}, {"processed": 0, "total": 9}]),
     {"processing": 2, "pending": 4, "done": 8, "total": 33}),
    # One running job without progress keeps the counts but drops the bar.
    (_answer(2, [None]), {"processing": 1, "pending": 2, "done": None, "total": None}),
    # So does a progress report the bar cannot use.
    (_answer(0, [{"processed": 1, "total": 2}, {"processed": -1, "total": 2}]),
     {"processing": 2, "pending": 0, "done": None, "total": None}),
])
def test_hindsight_counts_jobs_and_running_progress(monkeypatch, answer, expected):
    _queue(monkeypatch, answer)
    assert ai.hindsight_consolidation_counts() == expected


@pytest.mark.parametrize("answer,reason", [
    # A failed or impossible read is not an idle queue.
    (None, "unreachable"),
    (None, "unconfigured"),
    ([], None),
    ({"pending": 1}, None),
    ({"pending": -1, "processing": 0, "progress": []}, None),
    ({"pending": True, "processing": 0, "progress": []}, None),
    # One progress entry per running job, or the answer is not one state.
    ({"pending": 0, "processing": 2, "progress": [None]}, None),
])
def test_an_unreadable_queue_is_keine_daten_not_zero(monkeypatch, answer, reason):
    _queue(monkeypatch, answer, reason)
    assert ai.hindsight_consolidation_counts() is None


def test_the_queue_is_counted_in_one_statement_over_every_bank(monkeypatch):
    sent = _queue(monkeypatch, _answer(0, []))
    ai.hindsight_consolidation_counts()
    assert len(sent) == 1
    statement, variables = sent[0]
    assert variables == {}
    # No bank filter: all banks are counted in the same statement, so no two
    # banks are read at different moments.
    assert "bank_id" not in statement
    assert "operation_type = 'consolidation'" in statement
    assert "status IN ('pending', 'processing')" in statement
