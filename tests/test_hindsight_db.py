#!/usr/bin/env python3
"""Verify read-only queue snapshots with concurrent commits in a disposable Postgres."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any, cast

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / f"contents/code/{name}.py")
    assert spec and spec.loader
    module = cast(Any, importlib.util.module_from_spec(spec))
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


ai = _load("ai_services_status")
db = ai.hindsight_db


# --- connection and invocation, with a stand-in psql ------------------------

FAKE_PSQL = """#!/usr/bin/env python3
import json, os, sys, time
record = {"argv": sys.argv[1:], "stdin": sys.stdin.read(),
          "env": {key: os.environ.get(key) for key in ("PGPASSWORD", "PGOPTIONS", "PGCONNECT_TIMEOUT")}}
with open(os.environ.get("FAKE_PSQL_LOG", "/dev/null"), "w") as handle:
    json.dump(record, handle)
time.sleep(float(os.environ.get("FAKE_PSQL_SLEEP", "0")))
sys.stdout.write(os.environ.get("FAKE_PSQL_OUT", ""))
sys.exit(int(os.environ.get("FAKE_PSQL_EXIT", "0")))
"""


@pytest.fixture
def fake_psql(tmp_path, monkeypatch):
    script = tmp_path / "psql"
    script.write_text(FAKE_PSQL)
    script.chmod(0o755)
    log = tmp_path / "psql.json"
    # The helper hands psql a scrubbed environment, so the fake's knobs ride in
    # a wrapper script instead of the caller's environment.
    conn = db.Connection(psql=str(script), port=5999, user="hindsight", database="hindsight",
                         password="secret-pw-123")

    def run(out: str = "{}", code: int = 0, sleep: float = 0.0, statement: str = "SELECT 1",
            variables: dict | None = None, timeout: float = 5.0):
        wrapper = tmp_path / "wrapper"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"export FAKE_PSQL_LOG='{log}' FAKE_PSQL_OUT='{out}' FAKE_PSQL_EXIT={code} FAKE_PSQL_SLEEP={sleep}\n"
            f"exec '{sys.executable}' '{script}' \"$@\"\n")
        wrapper.chmod(0o755)
        result = db.query_json(statement, variables or {}, timeout,
                               db.Connection(psql=str(wrapper), port=conn.port, user=conn.user,
                                             database=conn.database, password=conn.password))
        record = json.loads(log.read_text()) if log.exists() else None
        return result, record
    return run


def test_one_statement_runs_in_one_read_only_snapshot_transaction(fake_psql):
    (value, reason), record = fake_psql(out='{"a": 1}', statement="SELECT json_build_object('a', 1)")
    assert (value, reason) == ({"a": 1}, None)
    assert record["stdin"] == (
        "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\nSELECT json_build_object('a', 1);\nCOMMIT;\n")
    # The session is read-only too, bounded in time, and reports UTC stamps.
    options = record["env"]["PGOPTIONS"]
    assert "-c default_transaction_read_only=on" in options
    assert "-c statement_timeout=5000" in options
    assert "-c TimeZone=UTC" in options


def test_the_password_reaches_psql_through_its_environment_only(fake_psql):
    (_, _), record = fake_psql()
    assert record["env"]["PGPASSWORD"] == "secret-pw-123"
    assert not any("secret-pw-123" in arg for arg in record["argv"])
    assert "secret-pw-123" not in record["stdin"]
    assert "secret-pw-123" not in repr(db.Connection("psql", 1, "u", "d", "secret-pw-123"))


def test_only_localhost_is_contacted_and_values_travel_as_psql_variables(fake_psql):
    (_, _), record = fake_psql(variables={"bank": "her'mes; DROP"})
    argv = record["argv"]
    assert argv[argv.index("-h") + 1] == "127.0.0.1"
    assert "-X" in argv  # no ~/.psqlrc
    assert "ON_ERROR_STOP=1" in argv
    assert "bank=her'mes; DROP" in argv and "schema=public" in argv
    assert "her'mes" not in record["stdin"]


@pytest.mark.parametrize("out,code", [("{}", 2), ("not json", 0), ("", 0)])
def test_a_failed_or_garbled_query_is_unreachable_not_empty(fake_psql, out, code):
    (value, reason), _ = fake_psql(out=out, code=code)
    assert (value, reason) == (None, "unreachable")


def test_a_hanging_psql_is_cut_off(fake_psql, monkeypatch):
    monkeypatch.setattr(db, "CONNECT_TIMEOUT_SECONDS", 0)
    started = time.monotonic()
    (value, reason), _ = fake_psql(sleep=30, timeout=0.2)
    assert (value, reason) == (None, "unreachable")
    assert time.monotonic() - started < 10


def test_a_missing_psql_binary_is_unreachable(tmp_path):
    conn = db.Connection(psql=str(tmp_path / "nope"), port=1, user="u", database="d", password="p")
    assert db.query_json("SELECT 1", {}, 1.0, conn) == (None, "unreachable")


def test_more_than_one_statement_is_refused():
    with pytest.raises(ValueError):
        db.snapshot_script("SELECT 1; SELECT 2")
    assert db.snapshot_script("SELECT 1;") == "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\nSELECT 1;\nCOMMIT;\n"


def _instance(home: Path, **overrides) -> Path:
    data = {"port": 5432, "username": "hindsight", "password": "pw", "database": "hindsight",
            "installation_dir": str(home / "installation"), "version": "18.7.0"}
    data.update(overrides)
    path = home / "instances" / "inst" / "instance.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def test_connection_prefers_the_instances_own_psql(tmp_path, monkeypatch):
    monkeypatch.delenv("SKYBOX_PSQL", raising=False)
    psql = tmp_path / "installation/18.7.0/bin/psql"
    psql.parent.mkdir(parents=True)
    psql.write_text("#!/bin/sh\n")
    psql.chmod(0o755)
    _instance(tmp_path)
    conn = db.connection("inst", tmp_path)
    assert conn is not None
    assert (conn.psql, conn.port, conn.user, conn.database, conn.password) == (
        str(psql), 5432, "hindsight", "hindsight", "pw")


def test_connection_falls_back_to_psql_on_path(tmp_path, monkeypatch):
    monkeypatch.delenv("SKYBOX_PSQL", raising=False)
    monkeypatch.setattr(db.shutil, "which", lambda name: "/usr/bin/psql" if name == "psql" else None)
    _instance(tmp_path)
    conn = db.connection("inst", tmp_path)
    assert conn is not None and conn.psql == "/usr/bin/psql"


@pytest.mark.parametrize("overrides", [
    {"port": "5432"}, {"port": 0}, {"port": True}, {"username": ""}, {"database": None}, {"password": 1},
])
def test_connection_rejects_an_unusable_instance_file(tmp_path, monkeypatch, overrides):
    monkeypatch.setattr(db.shutil, "which", lambda name: "/usr/bin/psql")
    _instance(tmp_path, **overrides)
    assert db.connection("inst", tmp_path) is None


@pytest.mark.parametrize("database", ["dbname=hindsight", "postgresql:///hindsight", "postgres:///hindsight"])
def test_connection_accepts_only_a_database_name_not_conninfo(tmp_path, monkeypatch, database):
    monkeypatch.delenv("SKYBOX_PSQL", raising=False)
    monkeypatch.setattr(db.shutil, "which", lambda name: "/usr/bin/psql")
    _instance(tmp_path, database=database)
    assert db.connection("inst", tmp_path) is None


@pytest.mark.parametrize("database", ["dbname=hindsight", "postgresql:///hindsight", "postgres:///hindsight"])
def test_query_rejects_conninfo_before_starting_psql(tmp_path, monkeypatch, database):
    def unexpected_psql(*args, **kwargs):
        pytest.fail("psql must not start when database is not a plain name")

    monkeypatch.setattr(db.subprocess, "run", unexpected_psql)
    conn = db.Connection(str(tmp_path / "psql"), 5432, "hindsight", database, "pw")
    assert db.query_json("SELECT 1", {}, 1.0, conn) == (None, "unconfigured")


def test_no_instance_or_no_psql_is_unconfigured(tmp_path, monkeypatch):
    monkeypatch.delenv("SKYBOX_PSQL", raising=False)
    monkeypatch.setattr(db.shutil, "which", lambda name: None)
    assert db.connection("inst", tmp_path) is None
    _instance(tmp_path)
    assert db.connection("inst", tmp_path) is None
    monkeypatch.setattr(db, "connection", lambda *a, **k: None)
    assert db.query_json("SELECT 1", {}, 1.0) == (None, "unconfigured")


# --- a real PostgreSQL --------------------------------------------------------

PASSWORD = "skybox-test-pw"
MARKER = "00000000-0000-0000-0000-0000000000ff"


def _server_bin() -> Path | None:
    candidates = []
    if os.environ.get("SKYBOX_PG_BIN"):
        candidates.append(Path(os.environ["SKYBOX_PG_BIN"]))
    candidates += sorted(Path.home().glob(".pg0/installation/*/bin"), reverse=True)
    candidates += sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True)
    initdb = shutil.which("initdb")
    if initdb:
        candidates.append(Path(initdb).parent)
    for path in candidates:
        if all(os.access(path / tool, os.X_OK) for tool in ("initdb", "pg_ctl", "psql")):
            return path
    return None


SCHEMA_SQL = """
CREATE SCHEMA IF NOT EXISTS {s};
CREATE TABLE {s}.banks (bank_id text PRIMARY KEY);
CREATE TABLE {s}.{ops} (
  operation_id uuid PRIMARY KEY, bank_id text NOT NULL REFERENCES {s}.banks,
  operation_type text NOT NULL, status text NOT NULL,
  result_metadata jsonb NOT NULL DEFAULT '{{}}'::jsonb);
"""

# The paused schema: the helper's tables are views over the real ones, and the
# view sleeps once, on the marker row, while ``control.pause`` is set.
PAUSE_SQL = """
CREATE TABLE paused.control (pause boolean NOT NULL);
INSERT INTO paused.control VALUES (false);
CREATE FUNCTION paused.gate(row_id uuid) RETURNS boolean LANGUAGE plpgsql VOLATILE AS $$
BEGIN
  IF row_id = '{marker}' AND (SELECT pause FROM paused.control) THEN
    PERFORM pg_sleep(1.5);
  END IF;
  RETURN true;
END $$;
CREATE VIEW paused.async_operations AS SELECT * FROM paused.ops_real WHERE paused.gate(operation_id);
""".replace("{marker}", MARKER)


class Postgres:
    def __init__(self, bin_dir: Path, base: Path):
        self.bin = bin_dir
        self.base = base
        self.data = base / "data"
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        (base / "pw").write_text(PASSWORD + "\n")
        self._run("initdb", "-D", str(self.data), "-U", "hindsight", f"--pwfile={base / 'pw'}",
                  "-A", "scram-sha-256", "-E", "UTF8", "--locale=C", "--no-sync")
        options = f"-p {self.port} -k {base} -c listen_addresses=127.0.0.1 -c fsync=off"
        self._run("pg_ctl", "-D", str(self.data), "-o", options, "-l", str(base / "log"), "-w", "start")
        self.sql("CREATE DATABASE hindsight", database="postgres")
        # pg0 layout, so the helper finds both the details and the psql binary.
        self.home = base / "pg0"
        instance = self.home / "instances" / "test" / "instance.json"
        instance.parent.mkdir(parents=True)
        instance.write_text(json.dumps({
            "port": self.port, "username": "hindsight", "password": PASSWORD, "database": "hindsight",
            "installation_dir": str(bin_dir.parent.parent), "version": bin_dir.parent.name}))

    def _run(self, tool: str, *args: str) -> None:
        subprocess.run([str(self.bin / tool), *args], check=True, capture_output=True, timeout=120)

    def sql(self, statement: str, database: str = "hindsight") -> str:
        env = {**os.environ, "PGPASSWORD": PASSWORD}
        result = subprocess.run(
            [str(self.bin / "psql"), "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
             "-p", str(self.port), "-U", "hindsight", "-d", database, "-f", "-"],
            input=statement, capture_output=True, text=True, env=env, timeout=60, check=False)
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def stop(self) -> None:
        subprocess.run([str(self.bin / "pg_ctl"), "-D", str(self.data), "-m", "immediate", "stop"],
                       capture_output=True, timeout=60, check=False)


@pytest.fixture(scope="module")
def pg(tmp_path_factory):
    bin_dir = _server_bin()
    if bin_dir is None:
        if os.environ.get("SKYBOX_REQUIRE_PG") == "1":
            pytest.fail("SKYBOX_REQUIRE_PG=1 but no PostgreSQL server binaries were found")
        pytest.skip("no PostgreSQL server binaries (initdb/pg_ctl/psql)")
    assert bin_dir is not None
    server = Postgres(bin_dir, tmp_path_factory.mktemp("pg"))
    try:
        server.sql(SCHEMA_SQL.format(s="public", ops="async_operations"))
        server.sql(SCHEMA_SQL.format(s="paused", ops="ops_real") + PAUSE_SQL)
        yield server
    finally:
        server.stop()


@pytest.fixture
def conn(pg):
    connection = db.connection("test", pg.home)
    assert connection is not None
    return connection


def test_a_plain_pg0_database_name_connects_to_the_configured_loopback_port(pg, conn):
    value, reason = db.query_json(
        "SELECT json_build_array(host(inet_server_addr()), inet_server_port(), current_database(), current_user)",
        {}, 5.0, conn,
    )
    assert reason is None
    assert value == ["127.0.0.1", pg.port, "hindsight", "hindsight"]


@pytest.fixture
def paused(pg, monkeypatch):
    """Point the helpers at the paused schema, starting from empty tables."""
    pg.sql("TRUNCATE paused.ops_real, paused.banks CASCADE;"
           "UPDATE paused.control SET pause = false")
    monkeypatch.setattr(db, "SCHEMA", "paused")
    return pg


def _uuid(n: int) -> str:
    return f"00000000-0000-0000-0000-{n:012x}"


def test_the_session_cannot_write(pg, conn):
    # Even a statement that tries to write is refused by the read-only snapshot.
    pg.sql("INSERT INTO public.banks VALUES ('ro-check') ON CONFLICT DO NOTHING")
    statement = "INSERT INTO public.banks VALUES ('written') RETURNING json_build_object('x', 1)"
    assert db.query_json(statement, {}, 5.0, conn) == (None, "unreachable")
    assert pg.sql("SELECT count(*) FROM public.banks WHERE bank_id = 'written'") == "0"
    value, reason = db.query_json(
        "SELECT json_build_object('ro', current_setting('transaction_read_only'),"
        " 'iso', current_setting('transaction_isolation'))", {}, 5.0, conn)
    assert (value, reason) == ({"ro": "on", "iso": "repeatable read"}, None)


def test_an_unreachable_database_is_reported_as_such(pg, conn):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]
    dead = db.Connection(psql=conn.psql, port=closed, user=conn.user, database=conn.database,
                         password=conn.password)
    assert ai.hindsight_consolidation_counts(dead) is None


def _commit_while_paused(pg, read, writes: list[str], fingerprint: str):
    """Run ``read`` with the view paused; commit each write while it sleeps.

    Returns ``(result, landed, states)``: whether the commits landed while the
    helper's statement was still running, and the fingerprint of the tables
    before and after each commit, read by a separate session.
    """
    pg.sql("UPDATE paused.control SET pause = true")
    result: dict[str, Any] = {}
    reader = threading.Thread(target=lambda: result.setdefault("value", read()))
    states = [pg.sql(fingerprint)]
    reader.start()
    try:
        deadline = time.monotonic() + 20
        while pg.sql("SELECT count(*) FROM pg_stat_activity WHERE application_name = 'skybox-live-monitor'"
                     " AND wait_event = 'PgSleep'") != "1":
            assert time.monotonic() < deadline, "the helper's statement never reached the pause"
            time.sleep(0.02)
        for write in writes:
            pg.sql(write)  # each one its own committed transaction
            states.append(pg.sql(fingerprint))
        # The commits are in while the helper's statement is still running.
        landed = pg.sql("SELECT count(*) FROM pg_stat_activity WHERE application_name = 'skybox-live-monitor'"
                        " AND state = 'active'") == "1"
    finally:
        reader.join(timeout=30)
        pg.sql("UPDATE paused.control SET pause = false")
    return result.get("value"), landed, states


OPS_FINGERPRINT = ("SELECT md5(COALESCE(string_agg(operation_id::text || ':' || status, ',' ORDER BY operation_id),"
                   " '')) FROM paused.ops_real")


JOB_A, JOB_B, JOB_M = _uuid(0xB1), _uuid(0xB2), MARKER


def _job(job_id: str, bank: str, status: str, progress: str = "NULL") -> str:
    metadata = "'{}'::jsonb" if progress == "NULL" else f"jsonb_build_object('progress', {progress}::jsonb)"
    return f"('{job_id}', '{bank}', 'consolidation', '{status}', {metadata})"


# The queue interleavings that counted a job twice or not at all, including the
# two-bank handoff (alpha read before, beta after the move, or the other way).
QUEUE_CASES = {
    "start_queue_finish_across_banks": (
        [_job(JOB_A, "alpha", "pending")],
        [f"UPDATE paused.ops_real SET status = 'processing' WHERE operation_id = '{JOB_A}'",
         "INSERT INTO paused.ops_real VALUES " + _job(JOB_B, "beta", "pending"),
         f"UPDATE paused.ops_real SET status = 'completed' WHERE operation_id = '{JOB_A}'"],
    ),
    "requeue_and_restart": (
        [_job(JOB_A, "alpha", "processing", """'{"processed": 1, "total": 4}'""")],
        [f"UPDATE paused.ops_real SET status = 'pending' WHERE operation_id = '{JOB_A}'",
         f"UPDATE paused.ops_real SET status = 'processing' WHERE operation_id = '{JOB_A}'",
         "INSERT INTO paused.ops_real VALUES " + _job(JOB_B, "beta", "pending")],
    ),
}


@pytest.mark.parametrize("case", sorted(QUEUE_CASES))
def test_a_job_changing_state_during_the_read_is_counted_once_over_all_banks(paused, conn, case):
    jobs, writes = QUEUE_CASES[case]
    paused.sql("INSERT INTO paused.banks VALUES ('alpha'), ('beta'), ('gamma')")
    # The marker job runs the whole time in a third bank; the view sleeps on it.
    marker = _job(JOB_M, "gamma", "processing", """'{"processed": 2, "total": 10}'""")
    paused.sql("INSERT INTO paused.ops_real VALUES " + ", ".join(jobs + [marker]))
    before = ai.hindsight_consolidation_counts(conn)

    during, landed, states = _commit_while_paused(
        paused, lambda: ai.hindsight_consolidation_counts(conn), writes, OPS_FINGERPRINT)
    after = ai.hindsight_consolidation_counts(conn)

    assert landed, "the writes must commit while the helper's statement runs"
    assert len(set(states)) > 1
    assert before is not None and after is not None
    # Counted in the state the queue had when the statement began: the job once.
    assert during == before


def test_control_the_same_handoff_breaks_a_per_bank_count(paused, conn):
    # The two-bank handoff read bank by bank (beta and gamma first, alpha after
    # the commits) counts a queue that never existed -- the reviewer's RUHE.
    jobs, writes = QUEUE_CASES["start_queue_finish_across_banks"]
    paused.sql("INSERT INTO paused.banks VALUES ('alpha'), ('beta'), ('gamma')")
    marker = _job(JOB_M, "gamma", "processing", """'{"processed": 2, "total": 10}'""")
    paused.sql("INSERT INTO paused.ops_real VALUES " + ", ".join(jobs + [marker]))
    per_bank = ("SELECT json_build_object('pending', COUNT(*) FILTER (WHERE status = 'pending'),"
                " 'processing', COUNT(*) FILTER (WHERE status = 'processing'))"
                " FROM :\"schema\".async_operations WHERE operation_type = 'consolidation'"
                " AND bank_id = ANY(string_to_array(:'banks', ','))")

    def bank_by_bank():
        first, _ = db.query_json(per_bank, {"banks": "beta,gamma"}, 10.0, conn)
        second, _ = db.query_json(per_bank, {"banks": "alpha"}, 10.0, conn)
        return {key: cast(dict, first)[key] + cast(dict, second)[key] for key in ("pending", "processing")}

    mixed, landed, _ = _commit_while_paused(paused, bank_by_bank, writes, OPS_FINGERPRINT)
    assert landed
    # Real states (pending, running): (1,1) -> (0,2) -> (1,2) -> (1,1); never (0,1).
    assert mixed == {"pending": 0, "processing": 1}


def test_the_queue_counts_every_bank_and_sums_the_running_progress(pg, conn, monkeypatch):
    monkeypatch.setattr(db, "SCHEMA", "public")
    pg.sql("TRUNCATE public.async_operations, public.banks CASCADE;"
           "INSERT INTO public.banks VALUES ('hermes'), ('bot:hotel');"
           "INSERT INTO public.async_operations VALUES "
           + ", ".join([
               _job(_uuid(1), "hermes", "processing", """'{"processed": 8, "total": 24}'"""),
               _job(_uuid(2), "bot:hotel", "processing", """'{"processed": 0, "total": 9}'"""),
               _job(_uuid(3), "hermes", "pending"), _job(_uuid(4), "bot:hotel", "pending"),
               _job(_uuid(5), "hermes", "completed"), _job(_uuid(6), "hermes", "failed"),
               "('" + _uuid(7) + "', 'hermes', 'retain', 'pending', '{}'::jsonb)",
           ]))
    assert ai.hindsight_consolidation_counts(conn) == {"processing": 2, "pending": 2, "done": 8, "total": 33}
    # A running job without progress keeps the counts but drops the bar.
    pg.sql(f"UPDATE public.async_operations SET result_metadata = '{{}}' WHERE operation_id = '{_uuid(2)}'")
    assert ai.hindsight_consolidation_counts(conn) == {"processing": 2, "pending": 2, "done": None, "total": None}
    pg.sql("DELETE FROM public.async_operations")
    assert ai.hindsight_consolidation_counts(conn) == {"processing": 0, "pending": 0, "done": None, "total": None}
