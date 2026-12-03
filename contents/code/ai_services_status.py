#!/usr/bin/env python3
"""Emit local AI service status as a single JSON line.

This helper only probes localhost and local machine state. It never sends
secrets, credentials, or remote traffic.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from http.client import HTTPException
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic
from typing import Any, cast
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


TIMEOUT = 2.5
HINDSIGHT_URL = "http://127.0.0.1:9177"
# Reads per bank before a moving queue is reported as unknown.
SNAPSHOT_ATTEMPTS = 3
# The operations list's largest page (the API rejects limit > 100).
OPERATIONS_PAGE = 100
ACTIVE_STATES = ("pending", "processing")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


LOCAL_OPENER = build_opener(ProxyHandler({}), NoRedirect())


@dataclass
class ServiceStatus:
    state: str = "unknown"
    detail: str = ""


def fetch_json(url: str) -> Any:
    try:
        req = Request(url, headers={"User-Agent": "skybox-live-monitor/1.0"})
        with LOCAL_OPENER.open(req, timeout=TIMEOUT) as response:
            raw = response.read().decode("utf-8", "replace")
        return json.loads(raw)
    except (HTTPException, OSError, ValueError, RecursionError):
        return None


def hermes_gateway_status() -> ServiceStatus:
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", "hermes-gateway.service"],
            capture_output=True, text=True, timeout=TIMEOUT, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ServiceStatus("unknown")
    out = (result.stdout or "").strip()
    if result.returncode == 0 and out == "active":
        return ServiceStatus("running")
    if result.returncode in {0, 3} and out in {"inactive", "failed"}:
        return ServiceStatus("down")
    return ServiceStatus("unknown")


def hindsight_status() -> ServiceStatus:
    data = fetch_json(f"{HINDSIGHT_URL}/health")
    if isinstance(data, dict):
        healthy = data.get("status") in ("ok", "healthy") or data.get("healthy") is True
        return ServiceStatus("healthy" if healthy else "error")
    return ServiceStatus("error")


def _operation_progress(operations: list) -> tuple[int, int] | None:
    """Sum the live worker progress over running operations, or None if unknown."""
    done = total = 0
    for operation in operations:
        progress = operation.get("progress") if isinstance(operation, dict) else None
        processed = progress.get("processed") if isinstance(progress, dict) else None
        op_total = progress.get("total") if isinstance(progress, dict) else None
        # One running job without a usable progress report makes the sum unknowable.
        if type(processed) is not int or processed < 0 or type(op_total) is not int or op_total < 0:
            return None
        done += processed
        total += op_total
    return done, total


def parse_time(value: object) -> datetime | None:
    """An ISO-8601 stamp from the API as an aware datetime, or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _job_state(row: dict) -> tuple:
    """What a job looked like on one read; any status change or progress write alters it."""
    return row.get("status"), row.get("updated_at"), row.get("retry_count")


def _reconcile(
    snapshot: tuple[list[dict], bool],
    before: tuple[dict[str, dict], bool],
    after: tuple[dict[str, dict], bool],
) -> tuple[int, int, int | None, int | None] | None:
    """``(pending, running, done, total)`` at the moment of ``snapshot``, or None.

    ``snapshot`` is the unfiltered page; ``before``/``after`` are the queued and
    running jobs read right before and right after it. None means the reads do
    not pin down one state of the queue, so the caller reads again.
    """
    rows, complete = snapshot
    active = {row["id"]: row for row in rows if row["status"] in ACTIVE_STATES}
    if not complete:
        before_rows, before_complete = before
        after_rows, after_complete = after
        if not (before_complete and after_complete):
            # Too many queued jobs to see them all beside the page.
            return None
        oldest = min(cast(datetime, parse_time(row["created_at"])) for row in rows)
        listed = {row["id"] for row in rows}
        for job_id in before_rows.keys() | after_rows.keys():
            if job_id in listed:
                continue  # the page itself says what this job was doing
            first, last = before_rows.get(job_id), after_rows.get(job_id)
            created = cast(datetime, parse_time(cast(dict, last or first)["created_at"]))
            if created > oldest:
                # The page holds every job newer than its oldest one, so a newer job
                # missing from it did not exist yet when the page was read.
                continue
            # Older than the page: count it only if it held still around the page.
            if first is None or last is None or _job_state(first) != _job_state(last):
                return None
            active[job_id] = last
    pending = sum(1 for row in active.values() if row["status"] == "pending")
    running = [row for row in active.values() if row["status"] == "processing"]
    summed = _operation_progress(running) if running else None
    done, total = summed if summed is not None else (None, None)
    return pending, len(running), done, total


def hindsight_consolidation_counts(base_url: str = HINDSIGHT_URL) -> dict[str, int | None] | None:
    """Count jobs, not facts, over every bank visible to the local API.

    ``done``/``total`` aggregate the worker progress of the running jobs so the
    dashboard can draw one real progress bar; they stay ``None`` while nothing
    runs or when any running job did not report progress.
    """
    url = f"{base_url}/v1/default/banks"
    # Bound the poll; do not report a partial bank inventory as a global count.
    catalog = fetch_json(f"{url}?limit=100")
    if not isinstance(catalog, dict):
        return None
    banks, total = catalog.get("banks"), catalog.get("total")
    if not isinstance(banks, list) or type(total) is not int or total != len(banks) or total > 100:
        return None
    ids: set[str] = set()
    for bank in banks:
        bank_id = bank.get("bank_id") if isinstance(bank, dict) else None
        if not isinstance(bank_id, str) or not bank_id or bank_id in ids:
            return None
        ids.add(bank_id)

    # Don't start new requests after a slow API has consumed the poll budget.
    deadline = monotonic() + 5

    def operations_url(bank_id: str, status: str | None) -> str:
        query = f"type=consolidation&limit={OPERATIONS_PAGE}"
        if status is not None:
            query = f"type=consolidation&status={status}&limit={OPERATIONS_PAGE}"
        return f"{url}/{quote(bank_id, safe='')}/operations?{query}"

    def read_rows(bank_id: str, status: str | None) -> tuple[list[dict], bool] | None:
        """One page of jobs as ``(rows, complete)``; ``None`` when the read failed.

        ``complete`` says the page holds every job matching the filter. It is
        judged by the page itself -- fewer rows than the limit -- because the
        API answers ``total`` from a second, separate query.
        """
        if monotonic() >= deadline:
            return None
        payload = fetch_json(operations_url(bank_id, status))
        operations = payload.get("operations") if isinstance(payload, dict) else None
        if not isinstance(operations, list):
            return None
        rows: list[dict] = []
        for row in operations:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
                return None
            if not isinstance(row.get("status"), str) or parse_time(row.get("created_at")) is None:
                return None
            rows.append(row)
        if len({row["id"] for row in rows}) != len(rows):
            return None
        return rows, len(rows) < OPERATIONS_PAGE

    def read_active(bank_id: str) -> tuple[dict[str, dict], bool] | None:
        """Queued and running jobs by id, from the two filtered lists."""
        active: dict[str, dict] = {}
        complete = True
        for status in ACTIVE_STATES:
            page = read_rows(bank_id, status)
            if page is None:
                return None
            rows, page_complete = page
            if any(row["status"] != status for row in rows):
                return None
            complete = complete and page_complete
            for row in rows:
                active[row["id"]] = row
        return active, complete

    def get_bank(bank_id: str) -> tuple[int, int, int | None, int | None] | None:
        """One consistent ``(pending, running, done, total)`` reading of a bank.

        The API filters on ONE status per request, so "wartet" and "läuft" read
        from two filtered lists come from two moments: a job that changed status
        between them was counted twice or not at all, and no bracketing of those
        two reads can rule that out. The counts therefore come from ONE unfiltered
        page of the bank's consolidation jobs -- a single query, so every status
        on it belongs to the same state of the queue.

        That page holds the newest ``OPERATIONS_PAGE`` jobs. When the bank has
        more, a job older than the page (a retried one, say) could still be
        queued or running at that moment. The filtered lists read right before
        and right after the page find such jobs; one is counted only when both
        reads show it unchanged (same status, same ``updated_at`` -- Hindsight
        stamps every status change and progress write there), because then its
        status at the moment of the page is known. Otherwise the poll is read
        again, and a queue that never holds still reads as unknown. (The one
        case this cannot see is a job older than the page that changes status
        at least twice inside the few milliseconds around it, so that neither
        filtered read finds it queued or running.)
        """
        for _ in range(SNAPSHOT_ATTEMPTS):
            before = read_active(bank_id)
            snapshot = read_rows(bank_id, None) if before is not None else None
            after = read_active(bank_id) if snapshot is not None else None
            if before is None or snapshot is None or after is None:
                return None
            reading = _reconcile(snapshot, before, after)
            if reading is not None:
                return reading
        # The queue kept moving through every attempt: no count is better than a wrong one.
        return None

    counts = {"processing": 0, "pending": 0, "done": None, "total": None}
    processing_count = pending_count = 0
    done_sum = total_sum = None
    progress_known = True
    with ThreadPoolExecutor(max_workers=8) as executor:
        jobs = {bank_id: executor.submit(get_bank, bank_id) for bank_id in ids}
        for bank_id, job in jobs.items():
            reading = job.result()
            if reading is None:
                return None
            pending, count, done, op_total = reading
            pending_count += pending
            processing_count += count
            if count > 0:
                if done is None or op_total is None:
                    progress_known = False
                else:
                    done_sum = (done_sum or 0) + done
                    total_sum = (total_sum or 0) + op_total
    if progress_known:
        counts["done"], counts["total"] = done_sum, total_sum
    counts["processing"], counts["pending"] = processing_count, pending_count
    return counts


def main() -> int:
    gateway = hermes_gateway_status()
    hindsight = hindsight_status()
    payload = {
        "gateway": gateway.state,
        "hindsight": hindsight.state,
        "consolidation": hindsight_consolidation_counts() if hindsight.state == "healthy" else None,
    }
    print(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
