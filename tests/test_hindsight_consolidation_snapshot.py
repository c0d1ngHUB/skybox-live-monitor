#!/usr/bin/env python3
"""Queued and running Hindsight jobs are counted from ONE state of the queue.

Hindsight filters its operations list on one status per request, so "wartet"
and "läuft" read from two filtered lists come from two moments. A job that
changed status between them was counted twice or not at all -- also when the
two filtered reads were bracketed by a third, because a job can change status
and change back between the brackets. The helper therefore counts from a single
unfiltered page of the queue and uses the filtered lists only for jobs older
than that page.

The fake API below keeps one queue and answers every read from its state at
that moment. Hooks change the queue between reads; every poll result must be a
state the queue actually was in.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import combinations_with_replacement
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

BASE = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)


class Queue:
    """One bank's consolidation jobs, answering the operations list like Hindsight.

    Rows are sorted newest first by ``created_at`` and cut at ``limit``; every
    status change or progress write stamps ``updated_at``, as Hindsight does.
    """

    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.tick = 0
        self.reads: list[str | None] = []
        # States the queue was in, as (pending, processing), in order.
        self.history: list[tuple[int, int]] = []
        # Called after a read was answered, with the index of that read.
        self.after_read: Callable[["Queue", int], None] | None = None

    def _now(self) -> str:
        self.tick += 1
        return (BASE + timedelta(milliseconds=self.tick)).isoformat()

    def _record(self) -> None:
        states = [job["status"] for job in self.jobs.values()]
        self.history.append((states.count("pending"), states.count("processing")))

    def add(self, job_id: str, status: str, age_minutes: float = 0.0) -> None:
        with self.lock:
            now = self._now()
            created = (BASE - timedelta(minutes=age_minutes)).isoformat() if age_minutes else now
            self.jobs[job_id] = {"id": job_id, "status": status, "created_at": created,
                                 "updated_at": now, "retry_count": 0,
                                 "progress": {"processed": 1, "total": 4} if status == "processing" else None}
            self._record()

    def set(self, job_id: str, status: str) -> None:
        with self.lock:
            job = self.jobs[job_id]
            job["status"] = status
            job["updated_at"] = self._now()
            job["progress"] = {"processed": 1, "total": 4} if status == "processing" else None
            self._record()

    def write_progress(self, job_id: str) -> None:
        with self.lock:
            job = self.jobs[job_id]
            job["progress"] = {"processed": job["progress"]["processed"] + 1, "total": 4}
            job["updated_at"] = self._now()

    def answer(self, status: str | None, limit: int) -> dict:
        with self.lock:
            rows = [dict(job) for job in self.jobs.values() if status is None or job["status"] == status]
            rows.sort(key=lambda row: row["created_at"], reverse=True)
            index = len(self.reads)
            self.reads.append(status)
            payload = {"total": len(rows), "operations": rows[:min(limit, 100)]}
            hook = self.after_read
        if hook is not None:
            hook(self, index)
        return payload


class _Server:
    """One fake API for the whole module; each poll points it at its own queue.

    Starting and stopping a server per poll costs half a second in
    ``shutdown()``, which the exhaustive interleavings below cannot afford.
    """

    def __init__(self) -> None:
        self.queue: Queue | None = None
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parts = urlsplit(self.path)
                queue = server.queue
                if queue is None:
                    self.send_response(503)
                    self.end_headers()
                    return
                if parts.path == "/v1/default/banks":
                    payload: dict = {"total": 1, "banks": [{"bank_id": "hermes"}]}
                elif parts.path == "/v1/default/banks/hermes/operations":
                    query = parse_qs(parts.query)
                    assert query["type"] == ["consolidation"]
                    payload = queue.answer(query.get("status", [None])[0], int(query["limit"][0]))
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode())

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


_SERVER: _Server | None = None


def _counts(queue: Queue):
    global _SERVER
    if _SERVER is None:
        _SERVER = _Server()
    _SERVER.queue = queue
    try:
        return ai.hindsight_consolidation_counts(f"http://127.0.0.1:{_SERVER.http.server_port}")
    finally:
        _SERVER.queue = None


def _pad(queue: Queue, count: int = 120) -> None:
    """Finished jobs newer than everything else, so older jobs fall off the first page."""
    for n in range(count):
        queue.add(f"done-{n}", "completed")


def _was_a_real_state(queue: Queue, counts: dict) -> bool:
    return (counts["pending"], counts["processing"]) in set(queue.history)


def _schedule(queue: Queue, steps: list[Callable[[Queue], None]], moments: tuple[int, ...]) -> None:
    """Run ``steps[n]`` right after the read with index ``moments[n]``."""
    def hook(q: Queue, index: int) -> None:
        for step, moment in zip(steps, moments):
            if moment == index:
                step(q)
    queue.after_read = hook


# The reviewer's reproduction (a): a running job falls back to "wartet" and
# starts again, so at every moment exactly one job is active. The old bracket
# read "läuft" twice with the same job and "wartet" in between: 1 + 1.
REQUEUE_AND_RESTART = [lambda q: q.set("job-a", "pending"), lambda q: q.set("job-a", "processing")]

# The reviewer's reproduction (b): A waits, starts, B is queued, A finishes.
# At least one job is active throughout; the old bracket read 0 + 0.
START_QUEUE_FINISH = [lambda q: q.set("job-a", "processing"), lambda q: q.add("job-b", "pending"),
                      lambda q: q.set("job-a", "completed")]

# Reads 0..4 are the first attempt (wartet, läuft, page, wartet, läuft); the
# range runs into the second attempt so a retry is exercised as well.
MOMENTS = range(10)


@pytest.mark.parametrize("old", [False, True], ids=["on-the-page", "older-than-the-page"])
@pytest.mark.parametrize("moments", list(combinations_with_replacement(MOMENTS, 2)))
def test_requeued_and_restarted_job_is_counted_once(moments, old):
    queue = Queue()
    if old:
        queue.add("job-a", "processing", age_minutes=60)
        _pad(queue)
    else:
        queue.add("job-a", "processing")
    _schedule(queue, REQUEUE_AND_RESTART, moments)

    counts = _counts(queue)

    assert counts is not None
    assert counts["processing"] + counts["pending"] == 1, (moments, counts)
    assert _was_a_real_state(queue, counts)


@pytest.mark.parametrize("old", [False, True], ids=["on-the-page", "older-than-the-page"])
@pytest.mark.parametrize("moments", list(combinations_with_replacement(MOMENTS, 3)))
def test_job_starting_while_another_is_queued_is_never_lost(moments, old):
    queue = Queue()
    if old:
        queue.add("job-a", "pending", age_minutes=60)
        _pad(queue)
    else:
        queue.add("job-a", "pending")
    _schedule(queue, START_QUEUE_FINISH, moments)

    counts = _counts(queue)

    assert counts is not None
    assert counts["processing"] + counts["pending"] >= 1, (moments, counts)
    assert _was_a_real_state(queue, counts), (moments, counts, queue.history)


def test_reviewer_case_a_in_the_old_read_order_reads_one_job():
    # Timing as reported: läuft (A runs) -> A falls back before the wartet read
    # -> A restarts before the last läuft read. Here: right after the first
    # read and right after the page.
    queue = Queue()
    queue.add("job-a", "processing")
    _schedule(queue, REQUEUE_AND_RESTART, (1, 2))

    assert _counts(queue) == {"processing": 0, "pending": 1, "done": None, "total": None}


def test_reviewer_case_b_in_the_old_read_order_reads_the_running_job():
    # A waits at the first read, runs at the next, B is queued and A finishes
    # before the last read. The page lands between: A runs, B not yet queued.
    queue = Queue()
    queue.add("job-a", "pending")
    _schedule(queue, START_QUEUE_FINISH, (0, 2, 3))

    assert _counts(queue) == {"processing": 1, "pending": 0, "done": 1, "total": 4}


def test_a_job_older_than_the_page_is_counted_when_it_holds_still():
    queue = Queue()
    queue.add("job-old", "pending", age_minutes=60)
    queue.add("job-run", "processing", age_minutes=50)
    _pad(queue)

    assert _counts(queue) == {"processing": 1, "pending": 1, "done": 1, "total": 4}


def test_a_job_older_than_the_page_that_never_holds_still_is_not_guessed():
    # Every read lands between two progress writes of an old running job: its
    # state at the moment of the page is never pinned down. Unknown beats a guess.
    queue = Queue()
    queue.add("job-old", "processing", age_minutes=60)
    _pad(queue)
    queue.after_read = lambda q, index: q.write_progress("job-old")

    assert _counts(queue) is None


def test_a_queue_moving_on_every_read_still_reads_from_one_page():
    # Every read starts another job. The page is a single read, so the poll
    # still lands on one state -- the one the queue was in at that read.
    queue = Queue()
    for n in range(50):
        queue.add(f"job-{n}", "pending")
    started = [0]

    def start_next(q: Queue, index: int) -> None:
        q.set(f"job-{started[0]}", "processing")
        started[0] += 1
    queue.after_read = start_next

    counts = _counts(queue)

    assert counts is not None
    assert counts["processing"] + counts["pending"] == 50
    assert _was_a_real_state(queue, counts)


def test_a_quiet_queue_is_read_without_retries():
    queue = Queue()
    queue.add("job-a", "pending")
    queue.add("job-b", "pending")
    queue.add("job-c", "processing")

    counts = _counts(queue)

    assert counts == {"processing": 1, "pending": 2, "done": 1, "total": 4}
    # wartet, läuft, the unfiltered page, wartet, läuft -- one round, nothing more.
    assert queue.reads == ["pending", "processing", None, "pending", "processing"]


def test_too_many_queued_jobs_to_check_beside_the_page_read_as_unknown():
    # 150 queued jobs: neither the page nor the "wartet" list shows them all,
    # so an older job on neither cannot be ruled out.
    queue = Queue()
    for n in range(150):
        queue.add(f"job-{n}", "pending")

    assert _counts(queue) is None
