#!/usr/bin/env python3
"""A job that moves from "wartet" to "läuft" during one poll is counted exactly once.

Hindsight has no single request for "pending and processing", so the helper
reads two filtered lists. A job that starts between the two reads used to
appear in both (counted twice) or in neither (missing).
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable, cast
from urllib.parse import parse_qs, urlsplit
import importlib.util
import json
import sys
import threading

import pytest

MODULE = Path(__file__).parents[1] / "contents/code/ai_services_status.py"
spec = importlib.util.spec_from_file_location("ai_services_status_snapshot", MODULE)
assert spec and spec.loader
ai = cast(Any, importlib.util.module_from_spec(spec))
sys.modules[spec.name] = ai
spec.loader.exec_module(ai)


class Queue:
    """One bank's consolidation jobs, answering the filtered list endpoint."""

    def __init__(self, jobs: dict[str, str]):
        self.jobs = dict(jobs)  # id -> status
        self.lock = threading.Lock()
        self.reads: list[str] = []
        # Called after a list read has been answered, with the status it asked for.
        self.after_read: Callable[["Queue", str], None] | None = None

    def answer(self, status: str) -> dict:
        with self.lock:
            rows = [{"id": job_id, "status": state,
                     "progress": {"processed": 1, "total": 4} if state == "processing" else None}
                    for job_id, state in self.jobs.items() if state == status]
            self.reads.append(status)
            payload = {"total": len(rows), "operations": rows}
            hook = self.after_read
        if hook is not None:
            hook(self, status)
        return payload

    def start(self, job_id: str) -> None:
        with self.lock:
            self.jobs[job_id] = "processing"


def _serve(queue: Queue):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parts = urlsplit(self.path)
            if parts.path == "/v1/default/banks":
                payload: dict = {"total": 1, "banks": [{"bank_id": "hermes"}]}
            elif parts.path == "/v1/default/banks/hermes/operations":
                query = parse_qs(parts.query)
                assert query["type"] == ["consolidation"]
                payload = queue.answer(query["status"][0])
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _counts(queue: Queue):
    server = _serve(queue)
    try:
        return ai.hindsight_consolidation_counts(f"http://127.0.0.1:{server.server_port}")
    finally:
        server.shutdown()


@pytest.mark.parametrize("moment", ["pending", "processing"])
def test_job_starting_between_the_two_reads_is_counted_once(moment):
    # The job starts right after the first read of the given list was answered.
    # Reading "wartet" first and "läuft" second used to count it twice; the other
    # order dropped it. The poll must land on one consistent state.
    queue = Queue({"job-a": "pending"})

    def start_once(q: Queue, status: str) -> None:
        if status == moment and q.jobs["job-a"] == "pending":
            q.start("job-a")
    queue.after_read = start_once

    counts = _counts(queue)

    assert counts is not None
    assert counts["processing"] + counts["pending"] == 1, counts
    assert counts == {"processing": 1, "pending": 0, "done": 1, "total": 4}


def test_job_starting_after_the_first_read_of_either_list_is_counted_once():
    # Same transition, timed on the very first list read whatever it asks for.
    # This is the order-independent form of the reproduction.
    queue = Queue({"job-a": "pending", "job-b": "processing"})

    def start_once(q: Queue, status: str) -> None:
        if q.jobs["job-a"] == "pending":
            q.start("job-a")
    queue.after_read = start_once

    counts = _counts(queue)

    assert counts == {"processing": 2, "pending": 0, "done": 2, "total": 8}


def test_a_job_falling_back_to_waiting_is_counted_once():
    # A retry or a released claim puts a running job back into the queue.
    queue = Queue({"job-a": "processing"})

    def requeue_once(q: Queue, status: str) -> None:
        with q.lock:
            if status == "processing" and q.jobs["job-a"] == "processing":
                q.jobs["job-a"] = "pending"
    queue.after_read = requeue_once

    assert _counts(queue) == {"processing": 0, "pending": 1, "done": None, "total": None}


def test_a_queue_that_never_holds_still_is_not_guessed():
    # Every read starts another job: no two reads agree, so there is no
    # consistent state to report. Unknown beats a wrong count.
    queue = Queue({f"job-{n}": "pending" for n in range(50)})
    started = [0]

    def start_next(q: Queue, status: str) -> None:
        q.start(f"job-{started[0]}")
        started[0] += 1
    queue.after_read = start_next

    assert _counts(queue) is None


def test_a_quiet_queue_is_read_without_retries():
    queue = Queue({"job-a": "pending", "job-b": "pending", "job-c": "processing"})

    counts = _counts(queue)

    assert counts == {"processing": 1, "pending": 2, "done": 1, "total": 4}
    # Bracketing read: läuft, wartet, läuft -- one round, nothing more.
    assert queue.reads == ["processing", "pending", "processing"]
