#!/usr/bin/env python3
"""Emit local AI service status as a single JSON line.

This helper only probes localhost and local machine state. It never sends
secrets, credentials, or remote traffic. The consolidation queue is read from
Hindsight's local Postgres in one read-only statement (``hindsight_db``); the
connection details stay inside this process and its psql child.
"""

from __future__ import annotations

import json
from http.client import HTTPException
from pathlib import Path
import subprocess
import sys
from dataclasses import dataclass
from typing import Any
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hindsight_db  # noqa: E402  (sibling helper module)


TIMEOUT = 2.5
HINDSIGHT_URL = "http://127.0.0.1:9177"
# Server-side cap for the queue count (one indexed GROUP over a few rows).
QUEUE_TIMEOUT = 2.5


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


# One statement over every bank: Postgres answers it from one MVCC snapshot, so
# each job is counted in exactly the state it had at that moment -- never twice
# while it moves from "wartet" to "läuft", never not at all, and no two banks
# are read at different moments (see ``hindsight_db``).
QUEUE_SQL = """
SELECT json_build_object(
  'pending', COUNT(*) FILTER (WHERE status = 'pending'),
  'processing', COUNT(*) FILTER (WHERE status = 'processing'),
  'progress', COALESCE(
    json_agg(result_metadata -> 'progress') FILTER (WHERE status = 'processing'), '[]'::json))
FROM :"schema".async_operations
WHERE operation_type = 'consolidation' AND status IN ('pending', 'processing')
"""


def hindsight_consolidation_counts(conn=None) -> dict[str, int | None] | None:
    """Count jobs, not facts, over every bank, from one committed state of the queue.

    ``done``/``total`` aggregate the worker progress of the running jobs so the
    dashboard can draw one real progress bar; they stay ``None`` while nothing
    runs or when any running job did not report progress. ``None`` overall
    means the queue could not be read -- KEINE DATEN, never a guessed zero.
    """
    value, reason = hindsight_db.query_json(QUEUE_SQL, {}, QUEUE_TIMEOUT, conn)
    if reason is not None or not isinstance(value, dict):
        return None
    pending, processing, progress = value.get("pending"), value.get("processing"), value.get("progress")
    if (
        type(pending) is not int or pending < 0
        or type(processing) is not int or processing < 0
        or not isinstance(progress, list) or len(progress) != processing
    ):
        return None
    summed = _operation_progress([{"progress": item} for item in progress]) if processing else None
    done, total = summed if summed is not None else (None, None)
    return {"processing": processing, "pending": pending, "done": done, "total": total}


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
