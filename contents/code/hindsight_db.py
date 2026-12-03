#!/usr/bin/env python3
"""Read the local Hindsight Postgres in ONE snapshot, read-only.

Why not the HTTP API: the card's figures are shares of the whole bank and the
job counts are global, but the API pages a bank 1,000 rows at a time, answers
``total`` from a separate query, filters operations on one status and one bank
per request -- every read is a different moment. No amount of bracketing those
reads proves that the rows came from one state: a row replaced across a page
boundary, a requeue that leaves ``updated_at`` alone, a job that changes bank
order all slip through and produce numbers of a bank or queue that never
existed. A single SQL statement does not have that problem. Postgres evaluates
it against one MVCC snapshot, whatever commits while it runs, so everything
it returns belongs to one committed state -- per bank and across banks.

The helpers therefore send exactly one data statement per poll, inside a
``REPEATABLE READ READ ONLY`` transaction on a session that is read-only by
default as well (belt and braces: neither can write a byte).

Connection: Hindsight runs on an embedded pg0 instance. Its connection details
live in ``~/.pg0/instances/<instance>/instance.json`` on this machine; the
helper reads them at run time, keeps none, and hands the password to ``psql``
through its environment only (never on the command line, never in output).
Only ``127.0.0.1`` is ever contacted. Without that file or a ``psql`` binary
the caller reports ``unconfigured`` -- never a guessed figure.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

INSTANCE = os.environ.get("HINDSIGHT_PG0_INSTANCE", "hindsight-embed-hermes")
# The API's "default" tenant is the Postgres schema "public".
SCHEMA = os.environ.get("HINDSIGHT_DB_SCHEMA", "public")
HOST = "127.0.0.1"
CONNECT_TIMEOUT_SECONDS = 3
# A migration holding an exclusive lock must not stall a poll.
LOCK_TIMEOUT_MS = 2000

# Error words shared with the QML card.
UNCONFIGURED = "unconfigured"
UNREACHABLE = "unreachable"


@dataclass(frozen=True)
class Connection:
    psql: str
    port: int
    user: str
    database: str
    password: str = field(repr=False)


def pg0_home() -> Path:
    return Path(os.environ.get("PG0_HOME") or Path.home() / ".pg0")


def _plain_database_name(value: object) -> str | None:
    # psql -d also accepts conninfo, whose settings would override -h/-p/-U.
    # Only pass plain pg0 database names, never a connection string or URI.
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", value):
        return value
    return None


def connection(instance: str = INSTANCE, home: Path | None = None) -> Connection | None:
    """The pg0 instance's connection details, or None when they cannot be found."""
    path = (home or pg0_home()) / "instances" / instance / "instance.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    port, user, password = (data.get(key) for key in ("port", "username", "password"))
    database = _plain_database_name(data.get("database"))
    if (
        type(port) is not int
        or not 0 < port < 65536
        or not isinstance(user, str)
        or not user
        or database is None
        or not isinstance(password, str)
    ):
        return None
    psql = _psql(data)
    if psql is None:
        return None
    return Connection(psql=psql, port=port, user=user, database=database, password=password)


def _psql(instance: dict) -> str | None:
    """The instance's own psql first (matching major version), then PATH."""
    override = os.environ.get("SKYBOX_PSQL")
    if override:
        return override if os.access(override, os.X_OK) else None
    installation, version = instance.get("installation_dir"), instance.get("version")
    if isinstance(installation, str) and isinstance(version, str) and installation and version:
        candidate = Path(installation) / version / "bin" / "psql"
        if os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which("psql")


def snapshot_script(statement: str) -> str:
    """The whole psql input: one statement inside one read-only snapshot transaction."""
    body = statement.strip().rstrip(";")
    if ";" in body:
        # One statement is the guarantee; a second one would be a second moment
        # in READ COMMITTED and is a design error here even under REPEATABLE READ.
        raise ValueError("snapshot_script takes exactly one SQL statement")
    return f"BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\n{body};\nCOMMIT;\n"


def query_json(
    statement: str,
    variables: dict[str, str],
    timeout: float,
    conn: Connection | None = None,
) -> tuple[object, str | None]:
    """Run ONE statement that selects one JSON value; ``(value, None)`` or ``(None, reason)``.

    ``variables`` reach the SQL as psql variables (``:'name'`` for a literal,
    ``:"name"`` for an identifier), so psql quotes them -- no value is ever
    spliced into the SQL text. ``schema`` is always provided.
    """
    conn = conn or connection()
    if conn is None:
        return None, UNCONFIGURED
    database = _plain_database_name(conn.database)
    if database is None:
        return None, UNCONFIGURED
    script = snapshot_script(statement)
    command = [
        conn.psql, "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1",
        "-h", HOST, "-p", str(conn.port), "-U", conn.user, "-d", database,
        "-v", f"schema={SCHEMA}",
    ]
    for name, value in variables.items():
        command += ["-v", f"{name}={value}"]
    command += ["-f", "-"]
    timeout_ms = max(1, int(timeout * 1000))
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "PGPASSWORD": conn.password,
        "PGCONNECT_TIMEOUT": str(CONNECT_TIMEOUT_SECONDS),
        "PGAPPNAME": "skybox-live-monitor",
        "PGCLIENTENCODING": "UTF8",
        # Read-only session, bounded runtime, UTC stamps in the JSON.
        "PGOPTIONS": (
            "-c default_transaction_read_only=on"
            f" -c statement_timeout={timeout_ms}"
            f" -c lock_timeout={LOCK_TIMEOUT_MS}"
            f" -c idle_in_transaction_session_timeout={timeout_ms}"
            " -c TimeZone=UTC"
        ),
    }
    try:
        result = subprocess.run(
            command, input=script, capture_output=True, text=True, encoding="utf-8",
            timeout=timeout + CONNECT_TIMEOUT_SECONDS + 1, env=env, check=False,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, UNREACHABLE
    if result.returncode != 0:
        return None, UNREACHABLE
    try:
        return json.loads(result.stdout), None
    except ValueError:
        return None, UNREACHABLE
