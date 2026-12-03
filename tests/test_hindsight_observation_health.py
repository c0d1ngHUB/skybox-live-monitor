#!/usr/bin/env python3
"""Tests for contents/code/hindsight_observation_health.py.

The bank "hermes" was deleted and rebuilt on 2026-10-02 22:15 UTC, so the old
"since the observation_scopes switch" comparison lost its reference. What the
card must report now is the merging health of the CURRENT bank:

- ``merge_pct`` share of observations backed by MORE than one raw fact. This is
  the direct quality signal: consolidation that never merges can only produce
  1:1 copies of raw facts.
- ``orphans``   raw facts (world/experience) that no observation references yet.
- ``lag_hours`` distance between the newest raw fact and the newest observation.
- ``scope_total`` distinct observation-scope tag sets (split = merge pool split).

The things worth pinning down are: each metric counts the right population, a
metric that cannot be measured is null (never 0.0, which would read as healthy on
the card), and an unreachable API blanks the card instead of leaving stale
numbers on screen.
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast
from urllib.parse import unquote

MODULE = Path(__file__).parents[1] / "contents/code/hindsight_observation_health.py"
spec = importlib.util.spec_from_file_location("hindsight_observation_health", MODULE)
assert spec and spec.loader
health = cast(Any, importlib.util.module_from_spec(spec))
sys.modules[spec.name] = health
spec.loader.exec_module(health)


def _obs(
    proof: int,
    tags: list[str] | None = None,
    mentioned: str = "",
    oid: str = "",
    sources: list[str] | None = None,
    text: str = "",
) -> dict:
    entry: dict[str, Any] = {"fact_type": "observation", "proof_count": proof, "tags": tags or []}
    if mentioned:
        entry["mentioned_at"] = mentioned
    if oid:
        entry["id"] = oid
    if sources is not None:
        entry["source_memory_ids"] = sources
    if text:
        entry["text"] = text
    return entry


def _fact(
    oid: str,
    mentioned: str = "",
    tags: list[str] | None = None,
    fact_type: str = "world",
    consolidated: str = "",
    text: str = "",
) -> dict:
    entry: dict[str, Any] = {"id": oid, "fact_type": fact_type, "tags": tags or []}
    if mentioned:
        entry["mentioned_at"] = mentioned
    if consolidated:
        entry["consolidated_at"] = consolidated
    if text:
        entry["text"] = text
    return entry


def test_summarize_counts_only_observations():
    items = [
        _obs(1, []),
        _obs(3, ["session:x"]),
        {"fact_type": "world", "proof_count": 1, "tags": []},
        {"fact_type": "experience", "proof_count": 1, "tags": []},
    ]
    payload = health.summarize(items)
    assert payload["observations"] == 2
    assert payload["tagless"] == 1
    assert payload["single_proof"] == 1
    assert payload["raw_facts"] == 2


def test_summarize_reports_both_percentages():
    items = [_obs(1, []), _obs(1, ["session:a"]), _obs(2, []), _obs(4, [])]
    payload = health.summarize(items)
    # 3 of 4 tagless, 2 of 4 single-proof
    assert payload["tagless_pct"] == 75.0
    assert payload["single_proof_pct"] == 50.0


def test_merge_share_counts_the_observations_that_absorbed_more_than_one_fact():
    items = [_obs(1, oid="a"), _obs(2, oid="b"), _obs(4, oid="c")]
    payload = health.summarize(items)
    # This is the number the card leads with: 2 of 3 observations are merges.
    assert payload["merged"] == 2
    assert payload["merge_pct"] == 66.7


def test_orphans_count_raw_facts_that_no_observation_references():
    items = [
        _fact("f1"),
        _fact("f2"),
        _fact("f3", fact_type="experience"),
        _obs(1, oid="o1", sources=["f1"]),
        _obs(2, oid="o2", sources=["f2", "f3"]),
    ]
    payload = health.summarize(items)
    assert payload["raw_facts"] == 3
    assert payload["orphans"] == 0

    items.append(_fact("f4"))
    payload = health.summarize(items)
    assert payload["raw_facts"] == 4
    assert payload["orphans"] == 1


def test_orphan_count_ignores_references_to_unknown_units():
    items = [_fact("f1"), _obs(1, oid="o1", sources=["f1", "deleted-unit"])]
    payload = health.summarize(items)
    # A reference to a unit that is not in the bank must not push the count
    # below zero or hide a real orphan.
    assert payload["orphans"] == 0

    payload = health.summarize([_fact("f1"), _fact("f2"), _obs(1, oid="o1", sources=["f1"])])
    assert payload["orphans"] == 1


def test_orphans_split_into_backlog_and_consolidated_unreferenced():
    # Hindsight >= 0.10 merges a losing fact's content into the surviving
    # observation but does not keep the losing fact's source_memory_ids
    # reference. Such a fact is consolidated (consolidated_at set) and its
    # content is covered -- a bookkeeping artifact, not a backlog. Only facts
    # WITHOUT consolidated_at are a real "consolidation never ran here" signal.
    items = [
        _fact("f1"),                                                   # real backlog: no reference, never consolidated
        _fact("f2", consolidated="2026-10-03T05:00:00+00:00"),         # consolidated but unreferenced: benign
        _obs(1, oid="o1", sources=["f3"]),
        _fact("f3", consolidated="2026-10-03T05:00:00+00:00"),         # referenced: not an orphan at all
    ]
    payload = health.summarize(items)
    assert payload["orphans"] == 2                     # total unreferenced (unchanged definition)
    assert payload["orphan_backlog"] == 1              # the only real backlog fact
    assert payload["orphan_consolidated"] == 1         # benign: processed, just no surviving reference

    # A fact whose consolidated_at cannot be parsed counts as backlog: the
    # card must not silently upgrade an unknown state into "benign".
    items.append(_fact("f4", consolidated="not-a-date"))
    payload = health.summarize(items)
    assert payload["orphans"] == 3
    assert payload["orphan_backlog"] == 2
    assert payload["orphan_consolidated"] == 1


def test_lag_hours_is_the_gap_between_the_newest_fact_and_the_newest_observation():
    # The newest raw fact is at 02:30, the newest observation only at 00:00: the
    # consolidation is 2.5h behind the raw material that is waiting for it.
    items = [
        _fact("f1", mentioned="2026-10-03T02:30:00+00:00"),
        _obs(1, mentioned="2026-10-03T00:00:00+00:00", sources=["f1"]),
    ]
    assert health.summarize(items)["lag_hours"] == 2.5


def test_lag_is_clamped_at_zero_and_null_when_unmeasurable():
    # Observations newer than the newest raw fact are not "ahead of schedule".
    ahead = [_fact("f1", mentioned="2026-10-03T00:00:00+00:00"), _obs(1, mentioned="2026-10-03T05:00:00+00:00")]
    assert health.summarize(ahead)["lag_hours"] == 0.0

    # No raw facts (or no observations) means the gap cannot be measured: this
    # must be None, not 0.0, so the card never shows a perfect backlog.
    assert health.summarize([_obs(1, mentioned="2026-10-03T05:00:00+00:00")])["lag_hours"] is None
    assert health.summarize([_fact("f1", mentioned="2026-10-03T05:00:00+00:00")])["lag_hours"] is None
    assert health.summarize([_fact("f1"), _obs(1, sources=["f1"])])["lag_hours"] is None


def test_unmeasurable_metrics_are_null_instead_of_zero_without_the_population():
    payload = health.summarize([_fact("f1")])
    # None, not 0.0: "no data" must not read as a perfect score on the card.
    assert payload["tagless_pct"] is None
    assert payload["single_proof_pct"] is None
    assert payload["merge_pct"] is None


def test_thresholds_travel_with_the_payload_and_the_frozen_reference_is_gone():
    payload = health.summarize([_obs(1, sources=["f1"]), _fact("f1")])
    # The card colours on these, so they travel with the data instead of being
    # duplicated as magic numbers on the QML side.
    assert payload["thresholds"] == {
        "merge_target_pct": 25.0,
        "merge_floor_pct": 15.0,
        "lag_ok_hours": 2.0,
        "untagged_share_warn_pct": 50.0,
        "consolidated_window_hours": 24.0,
        "orphan_check_min_containment_pct": 20.0,
    }
    # The frozen pre-reset reference (1009 observations / 37.6% merges) is NOT
    # shipped any more: the rebuilt bank happened to sit at the same merge share,
    # so the number invited a "same as before" reading that means nothing. The
    # card carries a rolling trend of its own polls instead.
    assert "reference_observations" not in payload
    assert "reference_merge_pct" not in payload
    assert "reference_at" not in payload


def test_scope_stats_count_the_untagged_scope_separately():
    pages = {
        0: {
            "total": 3,
            "scopes": [
                {"tags": [], "count": 44},
                {"tags": ["scope:private", "session:a"], "count": 12},
                {"tags": ["scope:private"], "count": 7},
            ],
        }
    }
    original = health.fetch_json
    health.fetch_json = lambda url: pages[int(url.rsplit("offset=", 1)[1])]
    try:
        stats = health.collect_scope_stats("http://api", "hermes")
    finally:
        health.fetch_json = original
    assert stats is not None
    assert stats["scope_total"] == 3
    assert stats["untagged_scopes"] == 1
    assert stats["untagged_observations"] == 44
    # The largest scope is the merge pool the bank actually consolidates into.
    assert stats["largest_scope_observations"] == 44
    assert stats["largest_scope_share_pct"] == 69.8


def test_scope_stats_never_invent_a_total_without_rows_or_a_total_field():
    original = health.fetch_json
    # An empty page with no `total` field: nothing to count, so the total must be
    # None (the card prints "?") instead of a confident zero.
    health.fetch_json = lambda url: {"scopes": []}
    try:
        stats = health.collect_scope_stats("http://api", "hermes")
    finally:
        health.fetch_json = original
    assert stats is not None
    assert stats["scope_total"] is None
    assert stats["untagged_observations"] == 0
    assert stats["largest_scope_observations"] == 0
    assert stats["largest_scope_share_pct"] is None

    # A real zero reported by the endpoint stays a zero.
    health.fetch_json = lambda url: {"total": 0, "scopes": []}
    try:
        stats = health.collect_scope_stats("http://api", "hermes")
    finally:
        health.fetch_json = original
    assert stats is not None
    assert stats["scope_total"] == 0


def test_scope_stats_fall_back_to_the_row_count_for_the_total():
    original = health.fetch_json
    health.fetch_json = lambda url: {"scopes": [{"tags": [], "count": 5}]}
    try:
        stats = health.collect_scope_stats("http://api", "hermes")
    finally:
        health.fetch_json = original
    assert stats is not None
    assert stats["scope_total"] == 1
    assert stats["untagged_observations"] == 5


def test_scope_stats_return_none_when_the_endpoint_is_unreachable():
    original = health.fetch_json
    health.fetch_json = lambda url: None
    try:
        # None, not a zero-filled dict: an unreachable API must blank the card.
        assert health.collect_scope_stats("http://api", "hermes") is None
    finally:
        health.fetch_json = original


def test_timestamps_with_and_without_timezone_are_both_parsed():
    assert health.parse_timestamp("2026-09-25T10:00:00Z") is not None
    assert health.parse_timestamp("2026-09-25T10:00:00+02:00") is not None
    assert health.parse_timestamp("2026-09-25T10:00:00") is not None
    assert health.parse_timestamp("") is None
    assert health.parse_timestamp(None) is None
    assert health.parse_timestamp("not a date") is None


# Stamps of rows written long before any pass: outside the write lookback.
OLD_STAMP = "2026-01-01T00:00:00+00:00"


class FakeBank:
    """One bank behind the list and stats endpoints, answered from ``rows`` at call time.

    ``rows`` is kept newest first, the order of the list API, which trims every
    page to ``cap`` rows like the live API (1,000); ``recent_cap`` does the same
    for the rows-written-since read. ``on_page(bank, offset)``
    runs before a page is cut and may write to the bank through ``write`` /
    ``insert`` / ``delete``, which stamp ``updated_at`` like Hindsight does.
    """

    def __init__(self, rows: list[dict], cap: int = 1000, recent_cap: int = 1000) -> None:
        self.rows = [dict(row) for row in rows]
        for row in self.rows:
            row.setdefault("updated_at", OLD_STAMP)
        self.cap = cap
        self.recent_cap = recent_cap
        self.requested: list[str] = []
        self.on_page: Any = None
        self.ticks = 0

    def now(self, seconds_ago: float = 0.0) -> str:
        self.ticks += 1
        moment = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago, microseconds=-self.ticks)
        return moment.isoformat()

    def insert(self, position: int, row: dict, stamp: str | None = None) -> None:
        self.rows.insert(position, {**row, "updated_at": stamp or self.now()})

    def delete(self, row_id: str) -> None:
        self.rows = [row for row in self.rows if row.get("id") != row_id]

    def stats(self) -> dict:
        nodes: dict[str, int] = {}
        for row in self.rows:
            nodes[str(row.get("fact_type") or "")] = nodes.get(str(row.get("fact_type") or ""), 0) + 1
        raw = [row for row in self.rows if row.get("fact_type") in ("world", "experience")]
        written = [health.parse_timestamp(row.get("updated_at")) for row in self.rows]
        consolidated = [health.parse_timestamp(row.get("consolidated_at")) for row in self.rows]
        written = [stamp for stamp in written if stamp is not None]
        consolidated = [stamp for stamp in consolidated if stamp is not None]
        return {
            "nodes_by_fact_type": nodes,
            "last_memory_write_at": max(written).isoformat() if written else None,
            "last_consolidated_at": max(consolidated).isoformat() if consolidated else None,
            "pending_consolidation": sum(1 for row in raw if row.get("consolidated_at") is None
                                         and row.get("consolidation_failed_at") is None),
            "failed_consolidation": sum(1 for row in raw if row.get("consolidation_failed_at") is not None),
        }

    def __call__(self, url: str):
        self.requested.append(url)
        path, _, query_text = url.partition("?")
        query = {key: unquote(value) for key, value in (part.split("=", 1) for part in query_text.split("&") if part)}
        if path.endswith("/stats"):
            return self.stats()
        if query.get("time_field") == "updated_at":
            since = health.parse_timestamp(query["start_date"])
            rows = [row for row in self.rows
                    if (health.parse_timestamp(row.get("updated_at")) or datetime.min.replace(tzinfo=timezone.utc)) >= since]
            rows.sort(key=lambda row: str(row.get("updated_at")), reverse=True)
            return {"items": [dict(row) for row in rows[:self.recent_cap]], "total": len(rows)}
        offset = int(query["offset"])
        if self.on_page is not None:
            self.on_page(self, offset)
        limit = min(int(query["limit"]), self.cap)
        return {"items": [dict(row) for row in self.rows[offset:offset + limit]],
                "total": len(self.rows), "limit": limit, "offset": offset}

    def passes(self) -> int:
        """Page reads that started at offset 0."""
        return sum(1 for url in self.requested if "/memories/list?limit=" in url and url.endswith("offset=0"))


def _with_api(fetch, call):
    original = health.fetch_json
    health.fetch_json = fetch
    try:
        return call()
    finally:
        health.fetch_json = original


def test_collect_reads_the_whole_bank_when_the_api_caps_the_page():
    # Live shape on 2026-12-03: 53,566 rows, pages trimmed to 1,000. The old loop
    # took the first short page for the end and summarised 1,000 rows as the bank.
    bank = FakeBank([{"id": str(n), "fact_type": "world"} for n in range(2500)])

    items = _with_api(bank, lambda: health.collect("http://api", "hermes"))

    assert items is not None
    assert len(items) == 2500
    assert {entry["id"] for entry in items} == {row["id"] for row in bank.rows}
    pages = [url for url in bank.requested if "/memories/list?limit=" in url]
    assert [url.rsplit("offset=", 1)[1] for url in pages] == ["0", "1000", "2000"]
    # One pass, bracketed by one witness read on each side.
    assert sum(1 for url in bank.requested if url.endswith("/stats?refresh=true")) == 2


def test_bank_metrics_cover_every_page_not_only_the_first():
    # First page: observations referencing every fact on page one -> 100 %.
    # Later pages: unreferenced facts. Only the full bank gives the real share.
    rows = [{"id": "obs", "fact_type": "observation", "proof_count": 2,
             "source_memory_ids": [str(n) for n in range(999)]}]
    rows += [{"id": str(n), "fact_type": "world"} for n in range(999)]
    rows += [{"id": f"late-{n}", "fact_type": "world"} for n in range(1000)]

    payload = health.summarize(_with_api(FakeBank(rows), lambda: health.collect("http://api", "hermes")))

    assert payload["raw_facts"] == 1999
    assert payload["referenced_pct"] == round(100.0 * 999 / 1999, 1)
    assert payload["referenced_pct"] != 100.0


def test_collect_drops_rows_a_write_pushed_onto_the_next_page():
    # Newest first: a write during the read pushes the last row of page one onto
    # page two. The pass is not the bank; the re-read is.
    bank = FakeBank([{"id": str(n), "fact_type": "world"} for n in range(1500)])

    def write_once(bank: FakeBank, offset: int) -> None:
        if offset == 1000 and bank.passes() == 1:
            bank.delete("1499")  # keep total stable: one row deleted, one inserted
            bank.insert(0, {"id": "new", "fact_type": "world"})
    bank.on_page = write_once

    items = _with_api(bank, lambda: health.collect("http://api", "hermes"))

    assert items is not None
    ids = [entry["id"] for entry in items]
    assert len(ids) == len(set(ids)) == 1500
    assert "new" in ids and "1499" not in ids
    assert bank.passes() == 2


# The reviewer's reproduction: API cap 2, the bank swaps rows across the page
# boundary while ``total``, the count per fact type and the uniqueness of the
# ids all stay the same.
#   before: obs-1 -> a,c  obs-2   fact a  fact b    ERFASST 50 % (c is gone)
#   after:  obs-3         obs-2   fact a  fact c    ERFASST  0 %
# Page one of the first state plus page two of the second is
#           obs-1 -> a,c  obs-2   fact a  fact c    ERFASST 100 %
# -- a bank that never existed.
CONSOLIDATED = "2026-01-01T00:00:00+00:00"


def _replacement_bank() -> FakeBank:
    return FakeBank([
        {"id": "obs-1", "fact_type": "observation", "proof_count": 2, "source_memory_ids": ["a", "c"]},
        {"id": "obs-2", "fact_type": "observation", "proof_count": 1, "source_memory_ids": []},
        {"id": "a", "fact_type": "world", "consolidated_at": CONSOLIDATED},
        {"id": "b", "fact_type": "world", "consolidated_at": CONSOLIDATED},
    ], cap=2)


def _swap(bank: FakeBank, stamp: str | None = None) -> None:
    bank.delete("obs-1")
    bank.delete("b")
    bank.insert(0, {"id": "obs-3", "fact_type": "observation", "proof_count": 1, "source_memory_ids": []}, stamp)
    bank.insert(3, {"id": "c", "fact_type": "world", "consolidated_at": CONSOLIDATED}, stamp)


def _swap_back(bank: FakeBank) -> None:
    bank.delete("obs-3")
    bank.delete("c")
    bank.insert(0, {"id": "obs-1", "fact_type": "observation", "proof_count": 2, "source_memory_ids": ["a", "c"]})
    bank.insert(3, {"id": "b", "fact_type": "world", "consolidated_at": CONSOLIDATED})


def _swap_during_first_pass(bank: FakeBank, stamp: str | None = None) -> None:
    def hook(bank: FakeBank, offset: int) -> None:
        if offset == 2 and bank.passes() == 1:
            _swap(bank, stamp)
    bank.on_page = hook


def test_the_swap_really_mixes_two_states_into_a_third():
    # Without any check, page one before and page two after the swap read 100 %.
    bank = _replacement_bank()
    first_page = [dict(row) for row in bank.rows[:2]]
    _swap(bank)
    mixed = first_page + [dict(row) for row in bank.rows[2:]]
    assert [row["id"] for row in mixed] == ["obs-1", "obs-2", "a", "c"]
    assert health.summarize(mixed)["referenced_pct"] == 100.0
    assert health.summarize(_replacement_bank().rows)["referenced_pct"] == 50.0
    assert health.summarize(bank.rows)["referenced_pct"] == 0.0


def test_rows_swapped_across_a_page_boundary_under_a_constant_total_are_not_mixed():
    bank = _replacement_bank()
    _swap_during_first_pass(bank)

    items = _with_api(bank, lambda: health.collect("http://api", "hermes"))

    assert items is not None
    assert [entry["id"] for entry in items] == ["obs-3", "obs-2", "a", "c"]
    assert health.summarize(items)["referenced_pct"] == 0.0
    assert bank.passes() == 2


def _bank_with_a_newer_write() -> tuple[FakeBank, str]:
    """The replacement bank whose newest write is younger than the swap below."""
    bank = _replacement_bank()
    bank.rows[1]["updated_at"] = bank.now(seconds_ago=1)
    return bank, bank.now(seconds_ago=5)


def test_a_swap_committed_by_an_older_transaction_is_still_noticed():
    # Hindsight stamps a write with the time its transaction STARTED. A swap
    # from a transaction older than the bank's newest write leaves the newest
    # stamp, the counts and ``total`` unchanged -- only the rows written since
    # shortly before the pass show it.
    bank, older = _bank_with_a_newer_write()
    _swap_during_first_pass(bank, stamp=older)
    before = bank.stats()

    items = _with_api(bank, lambda: health.collect("http://api", "hermes"))

    assert bank.stats() == before  # the aggregates alone cannot see this swap
    assert items is not None
    assert health.summarize(items)["referenced_pct"] == 0.0
    assert bank.passes() == 2


def test_without_the_write_lookback_the_older_transaction_would_slip_through(monkeypatch):
    # Control for the test above: with no lookback window the swap is invisible
    # and the never-existing 100 % comes back. This is why the window exists.
    monkeypatch.setattr(health, "WRITE_LOOKBACK_SECONDS", 0)
    bank, older = _bank_with_a_newer_write()
    _swap_during_first_pass(bank, stamp=older)

    items = _with_api(bank, lambda: health.collect("http://api", "hermes"))

    assert items is not None
    assert health.summarize(items)["referenced_pct"] == 100.0


def test_a_bank_that_swaps_on_every_pass_reads_as_incomplete():
    bank = _replacement_bank()

    def swap_every_pass(bank: FakeBank, offset: int) -> None:
        if offset == 2:
            _swap(bank) if bank.passes() % 2 else _swap_back(bank)
    bank.on_page = swap_every_pass

    assert _with_api(bank, lambda: health.collect_bank("http://api", "hermes")) == (None, "incomplete")
    assert bank.passes() == health.COLLECT_ATTEMPTS


def test_consolidation_bookkeeping_during_the_pass_is_noticed():
    # Marking facts consolidated does not stamp ``updated_at``. Here one fact
    # is requeued and another marked in the same moment, so the waiting count
    # stays the same; the newest ``consolidated_at`` still moves.
    bank = FakeBank([
        {"id": "x", "fact_type": "world", "consolidated_at": "2026-01-01T00:00:00+00:00"},
        {"id": "y", "fact_type": "world"},
        {"id": "z", "fact_type": "world"},
    ], cap=2)

    def bookkeeping_once(bank: FakeBank, offset: int) -> None:
        if offset == 2 and bank.passes() == 1:
            bank.rows[0]["consolidated_at"] = None
            bank.rows[2]["consolidated_at"] = bank.now()
    bank.on_page = bookkeeping_once

    items = _with_api(bank, lambda: health.collect("http://api", "hermes"))

    assert items is not None
    assert bank.passes() == 2
    assert health.summarize(items)["orphan_backlog"] == 2


def test_rows_that_do_not_reproduce_the_witness_are_not_a_bank():
    # The list hides a row the bank counts: the rows add up to the list's own
    # total but not to the bank, so they are not summarised as the bank.
    bank = FakeBank([{"id": str(n), "fact_type": "world"} for n in range(3)])
    stats = bank.stats
    bank.stats = lambda: {**stats(), "nodes_by_fact_type": {"world": 4}}  # type: ignore[method-assign]

    assert _with_api(bank, lambda: health.collect_bank("http://api", "hermes")) == (None, "incomplete")


def test_more_recent_writes_than_one_page_read_as_incomplete():
    bank = FakeBank([{"id": str(n), "fact_type": "world"} for n in range(3)], recent_cap=2)
    for row in bank.rows:
        row["updated_at"] = bank.now()

    assert _with_api(bank, lambda: health.collect_bank("http://api", "hermes")) == (None, "incomplete")


def test_an_api_without_the_write_witness_is_unverifiable():
    bank = FakeBank([{"id": "1", "fact_type": "world"}])
    stats = bank.stats

    def old_stats() -> dict:
        payload = stats()
        del payload["last_memory_write_at"]
        return payload
    bank.stats = old_stats  # type: ignore[method-assign]

    assert _with_api(bank, lambda: health.collect_bank("http://api", "hermes")) == (None, "unverifiable")


def test_collect_reports_none_without_a_total_to_check_against():
    bank = FakeBank([{"id": "1", "fact_type": "world"}])
    plain = bank.__call__

    def no_total(url: str):
        payload = plain(url)
        if "/memories/list?limit=" in url:
            payload.pop("total")
        return payload

    assert _with_api(no_total, lambda: health.collect("http://api", "hermes")) is None


def test_main_says_incomplete_when_the_bank_cannot_be_read_whole(capsys):
    bank = FakeBank([{"id": str(n), "fact_type": "world"} for n in range(1500)])
    counter = [0]

    def write_every_page(bank: FakeBank, offset: int) -> None:
        counter[0] += 1
        bank.insert(0, {"id": f"new-{counter[0]}", "fact_type": "world"})
    bank.on_page = write_every_page

    code = _with_api(bank, lambda: health.main([]))

    assert code == 1
    assert capsys.readouterr().out.strip() == '{"error":"incomplete"}'


def test_collect_returns_none_when_the_api_is_unreachable():
    original = health.fetch_json
    health.fetch_json = lambda url: None
    try:
        assert health.collect("http://api", "hermes") is None
    finally:
        health.fetch_json = original


def test_main_emits_an_explicit_error_payload_on_an_unreachable_api(capsys):
    original = health.fetch_json
    health.fetch_json = lambda url: None
    try:
        code = health.main([])
    finally:
        health.fetch_json = original
    assert code == 1
    out = capsys.readouterr().out
    assert '"error":"unreachable"' in out


def test_scope_stats_report_the_tag_drift_behind_the_scope_count():
    # A scope is the tag set of the source fact, and consolidation only merges
    # inside one scope. A scope that merely adds a tag to an existing tag set is
    # therefore tag drift: it splits a pool that already existed. The untagged
    # scope ("" tags) is excluded from the comparison -- every tagged scope is a
    # superset of it, which would report drift for a perfectly normal bank.
    pages = {
        0: {
            "total": 4,
            "scopes": [
                {"tags": [], "count": 40},
                {"tags": ["mm:a"], "count": 10},
                {"tags": ["mm:a", "mm:b"], "count": 6},
                {"tags": ["mm:c"], "count": 3},
            ],
        }
    }
    original = health.fetch_json
    health.fetch_json = lambda url: pages[int(url.rsplit("offset=", 1)[1])]
    try:
        stats = health.collect_scope_stats("http://api", "hermes")
    finally:
        health.fetch_json = original
    assert stats is not None
    assert stats["scope_total"] == 4
    assert stats["drift_scopes"] == 1          # only {mm:a, mm:b} wraps an existing scope
    assert stats["untagged_share_pct"] == 67.8  # 40 of 59 observations sit in the catch-all scope


def test_scope_share_is_null_without_rows_and_zero_without_an_untagged_scope():
    original = health.fetch_json
    # A bank with tagged scopes only: 0.0 is a real reading, not "unknown".
    health.fetch_json = lambda url: {"total": 1, "scopes": [{"tags": ["mm:a"], "count": 4}]}
    try:
        stats = health.collect_scope_stats("http://api", "hermes")
    finally:
        health.fetch_json = original
    assert stats is not None
    assert stats["untagged_share_pct"] == 0.0
    assert stats["drift_scopes"] == 0


def test_consolidation_throughput_is_measured_from_the_consolidated_at_stamps():
    # LAG stays near zero as long as any recent fact got consolidated, so it
    # cannot show whether consolidation is running at all. Counting the
    # consolidated_at stamps inside the window does.
    now = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)
    items = [
        _fact("f1", consolidated="2026-10-11T11:00:00+00:00"),   # 1h ago, referenced
        _fact("f2", consolidated="2026-10-11T06:00:00+00:00"),   # 6h ago, unreferenced
        _fact("f3", consolidated="2026-10-09T12:00:00+00:00"),   # outside the window
        _fact("f4"),                                            # never consolidated (backlog)
        _obs(2, oid="o1", sources=["f1"]),
    ]
    payload = health.summarize(items, now=now)
    assert payload["consolidated_recent"] == 2
    assert payload["consolidated_recent_unreferenced_pct"] == 50.0
    assert payload["consolidated_newest_hours"] == 1.0


def test_consolidation_throughput_is_null_instead_of_zero_without_the_population():
    payload = health.summarize([_obs(1)])
    # None, not 0: with no raw facts at all there is nothing to measure.
    assert payload["consolidated_recent"] is None
    assert payload["consolidated_newest_hours"] is None
    assert payload["consolidated_recent_unreferenced_pct"] is None

    # Facts that were never consolidated are a backlog, not throughput.
    payload = health.summarize([_fact("f1")])
    assert payload["consolidated_recent"] == 0
    assert payload["consolidated_newest_hours"] is None
    assert payload["consolidated_recent_unreferenced_pct"] is None


def test_orphan_audit_measures_whether_unreferenced_facts_left_a_trace():
    items = [
        _fact("f1", text="tokenaaa tokenbbb tokenccc tokenddd"),
        _fact("f2", text="tokeneEe tokenfff tokenGGG tokenhhh"),
        _fact("f3", text="tokeniii tokenjjj tokenkkk tokenlLl"),
        _fact("f9", text="referenced fact", consolidated="2026-10-11T11:00:00+00:00"),
        _obs(2, oid="o1", text="tokenaaa tokenbbb tokenccc tokenddd then tokeneEe later", sources=["f9"]),
        _obs(2, oid="o2", text="tokeneEe tokenfff survived", sources=["f9"]),
    ]
    payload = health.summarize(items)
    # f9 is referenced, so the sample is f1..f3.
    assert payload["orphan_check_sample"] == 3
    assert payload["orphan_check_verbatim"] == 1        # f1's text survives word for word
    assert payload["orphan_check_covered"] == 2         # f1 and f2 are covered above the threshold
    assert payload["orphan_check_median_containment"] == 0.5
    assert "rows" not in payload


def test_orphan_audit_is_deterministic_and_skips_facts_too_short_to_compare():
    items = [_fact("f1", text="zu kurz"), _fact("f2", text="ok")]
    audit = health.audit_orphans(items, [], sample_size=2)
    # Nothing distinctive to compare against: skipped, and never counted as a
    # failure -- a missing measurement must not read as content loss.
    assert audit["checked"] == 0
    assert audit["skipped"] == 2
    assert audit["median_containment"] is None

    many = [
        _fact(f"f{n}", text=f"token{n:03d}aaa token{n:03d}bbb token{n:03d}ccc token{n:03d}ddd")
        for n in range(9)
    ]
    first = health.audit_orphans(many, [], sample_size=3)
    second = health.audit_orphans(many, [], sample_size=3)
    ids = [row["id"] for row in first["rows"]]
    assert len(ids) == 3 and len(set(ids)) == 3
    # The same sample every poll: the number has to be comparable over time.
    assert ids == [row["id"] for row in second["rows"]]


def test_main_orphan_audit_mode_prints_the_sample_without_a_health_payload(capsys):
    items = [
        _fact("f1", text="tokenaaa tokenbbb tokenccc tokenddd"),
        _obs(1, oid="o1", text="tokenaaa tokenbbb tokenccc tokenddd", sources=["f9"]),
    ]
    original = health.collect_bank
    health.collect_bank = lambda api, bank: (items, None)
    try:
        code = health.main(["--orphan-audit", "--sample", "1"])
    finally:
        health.collect_bank = original
    assert code == 0
    out = capsys.readouterr().out
    assert '"checked":1' in out
    assert '"verbatim":1' in out
    assert '"merge_pct"' not in out
