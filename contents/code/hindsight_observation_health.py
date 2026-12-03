#!/usr/bin/env python3
"""Emit Hindsight observation-health indicators as a single JSON line.

Why this exists: the bank "hermes" was deleted and rebuilt on 2026-10-02 22:15
UTC, so the earlier guard -- comparing rows created after the
``observation_scopes="shared"`` switch against a frozen pre-switch plateau -- has
no reference left. The card therefore reports metrics that survive a rebuild and
that actually move when the quality of consolidation changes:

- ``merge_pct``  share of observations backed by MORE than one raw fact. This is
                 the direct quality signal: consolidation that never merges can
                 only produce 1:1 copies of raw facts. Higher is better.
- ``orphans``    raw facts (world/experience) that no observation references yet.
- ``orphan_backlog``  the subset of ``orphans`` WITHOUT ``consolidated_at`` --
                 the real "consolidation never ran here" signal the health
                 rule gates on. Hindsight >= 0.10 merges a losing fact's
                 content into the surviving observation without keeping its
                 source_memory_ids reference, so a processed fact can still
                 count in ``orphans``; ``orphan_consolidated`` is that benign
                 bookkeeping remainder and does NOT fail the card.
- ``lag_hours``  distance between the newest raw fact and the newest observation.
                 Small is good, but it is a weak signal on its own: observation
                 timestamps are copied from the source fact, so one recent
                 consolidation keeps it at 0.0h. ``consolidated_recent`` counts the
                 ``consolidated_at`` stamps of the last window instead, which is
                 what actually shows whether consolidation is running.
- ``scope_total`` distinct observation-scope tag sets. ``observation_scopes`` is
                 derived from the SOURCE fact's tags, and consolidation only
                 merges inside one scope -- so the scope split caps the merge
                 pool. A rising count with no new topic means tag drift, which
                 ``drift_scopes`` counts directly: scopes whose tag set merely
                 wraps an existing one. ``untagged_share_pct`` says how much of the
                 bank sits in the single untagged catch-all scope, because a count
                 of 51 scopes reads very differently when one of them holds 81%.
- ``orphan_check_*``  a deterministic sample audit of the unreferenced facts: how
                 much of each fact's own vocabulary survives in an observation.
                 Low containment is EXPECTED (consolidation paraphrases and the
                 fact row itself stays valid), so this is a baseline for changes,
                 never a pass/fail gate. ``--orphan-audit`` prints the rows on
                 demand.

The card colours on the thresholds shipped in ``thresholds`` so the numbers live
in one place instead of being duplicated as magic values in QML.

Context values stay in the tooltip only: the all-time tagless/single-proof
percentages are diluted by every row ever written.

Localhost only: it reads the local Hindsight API. No credentials, no writes to
the bank, no remote traffic (``stats?refresh=true`` only makes the API recompute
its own short-lived stats cache). Never invokes a model, so polling it costs no
inference tokens -- everything here is counted from rows the API already returns.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

API = os.environ.get("HINDSIGHT_API_URL", "http://127.0.0.1:9177").rstrip("/")
BANK = os.environ.get("HINDSIGHT_HEALTH_BANK", "hermes")
TIMEOUT = 10.0
# Requested page size. The API trims it to its own maximum (1,000), so the loop
# advances by the rows actually returned and stops on ``total``, never on a
# short page.
PAGE = 1000
SCOPES_PAGE = 1000
# A pass that a concurrent write disturbed is read again, at most this often.
COLLECT_ATTEMPTS = 3
MAX_ROWS = 2_000_000
# Rows written this long before a pass are re-read around it (``_bank_witness``).
# It bounds how long a Hindsight write transaction may run and still be noticed;
# its writes are short, the LLM calls run outside any transaction.
WRITE_LOOKBACK_SECONDS = 600

RAW_FACT_TYPES = ("world", "experience")

# Colour thresholds. Kept here (not in QML) so the card and any offline analysis
# agree, and shipped inside the payload as ``thresholds``.
MERGE_TARGET_PCT = 25.0
MERGE_FLOOR_PCT = 15.0
LAG_OK_HOURS = 2.0
# Share of observations sitting in the untagged catch-all scope above which the
# tooltip calls the scope split out: the merge pool is then one big bucket.
UNTAGGED_SHARE_WARN_PCT = 50.0
# Window for the consolidation throughput (``consolidated_recent``).
CONSOLIDATED_WINDOW_HOURS = 24.0
# Content-trace audit of the unreferenced facts (``orphan_check_*``). The audit works
# with a 0..1 fraction; the payload ships the percentage so every threshold the card
# reads is a percentage.
ORPHAN_CHECK_SAMPLE = 24
ORPHAN_CHECK_MIN_CONTAINMENT = 0.2
ORPHAN_CHECK_MIN_CONTAINMENT_PCT = round(ORPHAN_CHECK_MIN_CONTAINMENT * 100.0, 1)
ORPHAN_TOKEN_MIN_LEN = 6
ORPHAN_TOKEN_MIN_COUNT = 4
ORPHAN_VERBATIM_CHARS = 40

# A word long enough to be a content fingerprint. Bare numbers (ids, timestamps,
# version strings) appear all over the bank and would make unrelated rows look
# related, so they are filtered out after the match.
TOKEN_RE = re.compile(r"[0-9A-Za-z_.\-/]{%d,}" % ORPHAN_TOKEN_MIN_LEN)


def fetch_json(url: str):
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "hindsight-observation-health/1.0"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError, TimeoutError, OSError):
        return None


def parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _pct(part: int, whole: int) -> float | None:
    """Percentage as a float, or None when there is no population to divide by.

    None rather than 0.0: an empty bank must not read as a perfect score.
    """
    return round(100.0 * part / whole, 1) if whole else None


def distinctive_tokens(text: object) -> set[str]:
    """Long-enough words of ``text``, lowercased, bare numbers dropped."""
    if not isinstance(text, str) or not text:
        return set()
    tokens = set()
    for word in TOKEN_RE.findall(text):
        digits = word.replace("-", "").replace("_", "").replace(".", "").replace("/", "")
        if digits.isdigit():
            continue
        tokens.add(word.lower())
    return tokens


def normalized(text: object) -> str:
    """Whitespace-collapsed lowercase text, for the verbatim containment check."""
    return " ".join(text.split()).lower() if isinstance(text, str) else ""


def even_sample(entries: list, size: int) -> list:
    """Deterministic sample spread over the whole list: no RNG, same input -> same pick.

    A random sample would move every poll and make the audit number incomparable;
    an evenly spread one also covers the whole bank instead of only its newest rows.
    """
    if size <= 0 or not entries:
        return []
    if len(entries) <= size:
        return list(entries)
    if size == 1:
        return [entries[0]]
    picked = []
    seen = set()
    for index in range(size):
        position = round(index * (len(entries) - 1) / (size - 1))
        if position in seen:
            continue
        seen.add(position)
        picked.append(entries[position])
    return picked


def _read_pages(api: str, bank: str) -> tuple[list[dict] | None, str | None]:
    """Every page of the bank once; ``(items, None)`` only when they add up to ``total``.

    The API trims ``limit`` to its own page size (1,000 on 2026-12-03) and says
    so only through ``total``. A short page is therefore NOT the end: paging
    stops when the offset reaches ``total``. Offset paging over a list sorted
    newest first shifts while Hindsight writes, so a pass whose rows -- counted
    once per id -- do not add up to an unchanged ``total`` is not a whole bank.
    Adding up is necessary, not sufficient: a row replaced by another across a
    page boundary leaves ``total`` and the id count intact. ``_collect_once``
    rules that out.
    """
    items: list[dict] = []
    seen: set[str] = set()
    expected = None
    offset = 0
    while True:
        page = fetch_json(f"{api}/v1/default/banks/{bank}/memories/list?limit={PAGE}&offset={offset}")
        if not isinstance(page, dict):
            return None, "unreachable"
        batch = page.get("items")
        if batch is None:
            batch = page.get("memories")
        total = page.get("total")
        if not isinstance(batch, list) or type(total) is not int or total < 0:
            return None, "incomplete"
        if expected is None:
            expected = total
        elif total != expected:
            return None, "incomplete"
        for entry in batch:
            if not isinstance(entry, dict):
                continue
            key = entry.get("id")
            if key is not None:
                key = str(key)
                if key in seen:
                    continue
                seen.add(key)
            items.append(entry)
        offset += len(batch)
        if offset >= expected or not batch:
            break
        if offset > MAX_ROWS:  # runaway guard
            return None, "incomplete"
    if len(items) != expected:
        return None, "incomplete"
    return items, None


def _stamp_key(value: object) -> datetime | None | str:
    """A timestamp in comparable form; an unparseable one stays a distinct string."""
    parsed = parse_timestamp(value)
    if parsed is not None:
        return parsed
    return None if value is None else f"invalid:{value!r}"


def _bank_witness(api: str, bank: str, since: str) -> tuple[dict | None, str | None]:
    """What every write to the bank changes, read in two requests.

    * ``stats?refresh=true`` -- the row count per fact type, the newest
      ``updated_at`` and ``consolidated_at`` in the bank, and how many raw facts
      wait for or failed consolidation. The last four come from one query.
      Hindsight stamps ``updated_at`` on every write to a memory; only the
      consolidation bookkeeping leaves it alone and is covered by the other
      fields instead. Deleting a row changes a count.
    * every row written since ``since`` (``time_field=updated_at``). A write
      transaction stamps the time it STARTED, so one that began before the
      pass but committed during it can sit below the newest stamp; it still
      shows up here as a new or changed row.
    """
    stats = fetch_json(f"{api}/v1/default/banks/{bank}/stats?refresh=true")
    if not isinstance(stats, dict):
        return None, "unreachable"
    nodes = stats.get("nodes_by_fact_type")
    pending, failed = stats.get("pending_consolidation"), stats.get("failed_consolidation")
    if (
        not isinstance(nodes, dict)
        or any(not isinstance(key, str) or type(count) is not int or count < 0 for key, count in nodes.items())
        or "last_memory_write_at" not in stats
        or "last_consolidated_at" not in stats
        or type(pending) is not int
        or type(failed) is not int
    ):
        # An API without these fields cannot say whether the bank moved.
        return None, "unverifiable"
    recent = fetch_json(
        f"{api}/v1/default/banks/{bank}/memories/list?time_field=updated_at"
        f"&start_date={quote(since, safe='')}&limit={PAGE}&offset=0"
    )
    if not isinstance(recent, dict):
        return None, "unreachable"
    rows, total = recent.get("items"), recent.get("total")
    if not isinstance(rows, list) or type(total) is not int or len(rows) != total:
        # More recent writes than one page, or they moved under the read.
        return None, "incomplete"
    written: set[tuple[str, str]] = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("id") is None or not isinstance(row.get("updated_at"), str):
            return None, "unverifiable"
        written.add((str(row["id"]), row["updated_at"]))
    return {
        "nodes": {key: count for key, count in nodes.items() if count},
        "last_write": _stamp_key(stats["last_memory_write_at"]),
        "last_consolidated": _stamp_key(stats["last_consolidated_at"]),
        "pending": pending,
        "failed": failed,
        "written": frozenset(written),
    }, None


def _matches_witness(items: list[dict], witness: dict) -> bool:
    """Whether the rows read are exactly the bank the witness describes.

    The witness aggregates are recomputed from the rows: the same counts per
    fact type, the same newest stamps, the same waiting and failed facts, and
    every recently written row in the version that was written.
    """
    nodes: dict[str, int] = {}
    newest_write = newest_consolidated = None
    pending = failed = 0
    stamps: dict[str, object] = {}
    for entry in items:
        fact_type = str(entry.get("fact_type") or "")
        nodes[fact_type] = nodes.get(fact_type, 0) + 1
        written = parse_timestamp(entry.get("updated_at"))
        if written is not None and (newest_write is None or written > newest_write):
            newest_write = written
        consolidated = parse_timestamp(entry.get("consolidated_at"))
        if consolidated is not None and (newest_consolidated is None or consolidated > newest_consolidated):
            newest_consolidated = consolidated
        if fact_type in RAW_FACT_TYPES:
            if entry.get("consolidation_failed_at") is not None:
                failed += 1
            elif entry.get("consolidated_at") is None:
                pending += 1
        if entry.get("id") is not None:
            stamps[str(entry["id"])] = entry.get("updated_at")
    return (
        nodes == witness["nodes"]
        and newest_write == witness["last_write"]
        and newest_consolidated == witness["last_consolidated"]
        and pending == witness["pending"]
        and failed == witness["failed"]
        and all(stamps.get(row_id) == stamp for row_id, stamp in witness["written"])
    )


def _collect_once(api: str, bank: str) -> tuple[list[dict] | None, str | None]:
    """One whole, consistent read of the bank; ``(items, None)`` or ``(None, reason)``.

    The list API offers no snapshot across pages, so the pass is bracketed by
    two reads of a write witness (``_bank_witness``). Only when both agree did
    no write land during the pass, and the rows are accepted only when they
    reproduce that witness themselves. Anything else is ``incomplete``: the card
    shows no figure rather than one taken from a bank state that never existed.
    """
    since = (datetime.now(timezone.utc) - timedelta(seconds=WRITE_LOOKBACK_SECONDS)).isoformat()
    before, reason = _bank_witness(api, bank, since)
    if before is None:
        return None, reason
    items, reason = _read_pages(api, bank)
    if items is None:
        return None, reason
    after, reason = _bank_witness(api, bank, since)
    if after is None:
        return None, reason
    if before != after or not _matches_witness(items, after):
        return None, "incomplete"
    return items, None


def collect_bank(api: str, bank: str) -> tuple[list[dict] | None, str | None]:
    """The whole bank, retried when a write moved rows between pages.

    Returns ``(None, reason)`` rather than a partial bank: every number on the
    card is a share of the WHOLE bank, so a first page alone would read as a
    bank-wide figure (it showed ERFASST 100 % from 1,000 of 53,566 rows).
    """
    reason = "incomplete"
    for _ in range(COLLECT_ATTEMPTS):
        items, reason = _collect_once(api, bank)
        if items is not None:
            return items, None
        if reason == "unreachable":
            break
    return None, reason


def collect(api: str, bank: str) -> list[dict] | None:
    return collect_bank(api, bank)[0]


def split_memories(items: list[dict]) -> tuple[list[dict], list[dict], set[str], list[dict]]:
    """Split the bank into observations, raw facts, referenced ids and orphans.

    A raw fact counts as orphaned when no observation points at it. A fact
    carrying no id cannot be matched at all, so it is not scored as orphan --
    a missing id is a different defect and must not inflate this number.
    """
    observations = [entry for entry in items if str(entry.get("fact_type") or "") == "observation"]
    raw_facts = [entry for entry in items if str(entry.get("fact_type") or "") in RAW_FACT_TYPES]
    referenced: set[str] = set()
    for entry in observations:
        for source_id in entry.get("source_memory_ids") or []:
            referenced.add(str(source_id))
    orphan_entries = [entry for entry in raw_facts if entry.get("id") and str(entry["id"]) not in referenced]
    return observations, raw_facts, referenced, orphan_entries


def collect_scope_stats(api: str, bank: str) -> dict | None:
    """Count observation-scope tag sets and how the observations distribute over them.

    This is the signal that says whether consolidation even has a merge pool:
    ``observation_scopes`` comes from the source fact's tags, and merging only
    happens inside one scope, so a fragmented bank cannot merge.

    Returns ``None`` when the API is unreachable, and ``{"scopes": None}``
    when the endpoint exists but reports no rows and no total -- the caller must
    then show ``?`` rather than inventing a zero.
    """
    scopes: list[dict] = []
    offset = 0
    while True:
        page = fetch_json(f"{api}/v1/default/banks/{bank}/observations/scopes?limit={SCOPES_PAGE}&offset={offset}")
        if not isinstance(page, dict):
            return None
        batch = page.get("scopes")
        if not isinstance(batch, list):
            return {"scopes": None}
        scopes.extend(entry for entry in batch if isinstance(entry, dict))
        if len(batch) < SCOPES_PAGE:
            break
        offset += SCOPES_PAGE
        if offset > 100000:  # runaway guard
            break

    total = None
    reported = page.get("total")
    if isinstance(reported, int):
        total = reported
    elif scopes:
        total = len(scopes)

    untagged = [entry for entry in scopes if not (entry.get("tags") or [])]
    untagged_count = sum(int(entry.get("count") or 0) for entry in untagged)

    counts = [int(entry.get("count") or 0) for entry in scopes]
    largest = max(counts) if counts else 0
    summed = sum(counts)

    # Tag drift: a scope whose tag set merely wraps another, non-empty tag set.
    # Consolidation can only merge inside one scope, so such a scope splits a pool
    # that already existed. The untagged scope is excluded from the comparison --
    # every tagged scope is a superset of it, which would flag a normal bank.
    tagged_sets = [frozenset(entry.get("tags") or []) for entry in scopes]
    tagged_sets = [tags for tags in tagged_sets if tags]
    drift_scopes = sum(1 for tags in tagged_sets if any(other < tags for other in tagged_sets))

    return {
        "scope_total": total,
        "untagged_scopes": len(untagged),
        "untagged_observations": untagged_count,
        "untagged_share_pct": _pct(untagged_count, summed),
        "drift_scopes": drift_scopes,
        "tagged_scopes": len(tagged_sets),
        "largest_scope_observations": largest,
        "largest_scope_share_pct": _pct(largest, summed),
    }


def audit_orphans(
    orphan_facts: list[dict],
    observations: list[dict],
    sample_size: int = ORPHAN_CHECK_SAMPLE,
    min_containment: float = ORPHAN_CHECK_MIN_CONTAINMENT,
) -> dict:
    """Measure what the unreferenced facts left behind in the observations.

    Hindsight merges a losing fact's content into the surviving observation but
    keeps no source reference, so ``orphans`` cannot be judged from the reference
    lists alone. This samples the unreferenced facts deterministically and measures
    per fact how much of its own vocabulary shows up inside a single observation:

    * ``verbatim``    the fact's text survives word for word in an observation.
    * ``containment`` share of the fact's distinctive tokens present in the best
                      matching observation.

    Low containment is EXPECTED and not a defect: consolidation rewrites the
    content, and the fact row itself stays in the bank, valid and retrievable. The
    value is a baseline -- if it collapses between two days, content is being lost
    instead of paraphrased. Rows with too few distinctive tokens are SKIPPED rather
    than counted as uncovered, because a missing measurement must not read as loss.
    """
    observation_tokens: list[set[str]] = []
    observation_texts: list[str] = []
    for entry in observations:
        tokens = distinctive_tokens(entry.get("text"))
        if not tokens:
            continue
        observation_tokens.append(tokens)
        observation_texts.append(normalized(entry.get("text")))

    rows = []
    skipped = 0
    for entry in even_sample(orphan_facts, sample_size):
        text = entry.get("text")
        tokens = distinctive_tokens(text)
        if len(tokens) < ORPHAN_TOKEN_MIN_COUNT:
            skipped += 1
            continue
        needle = normalized(text)[:ORPHAN_VERBATIM_CHARS]
        verbatim = bool(needle) and any(needle in hay for hay in observation_texts)
        best = 0.0
        for other in observation_tokens:
            overlap = len(tokens & other)
            if overlap:
                best = max(best, overlap / len(tokens))
        rows.append({"id": str(entry.get("id") or ""), "containment": round(best, 2), "verbatim": verbatim})

    containments = [row["containment"] for row in rows]
    return {
        "checked": len(rows),
        "skipped": skipped,
        "verbatim": sum(1 for row in rows if row["verbatim"]),
        "covered": sum(1 for row in rows if row["containment"] >= min_containment),
        "median_containment": round(statistics.median(containments), 2) if containments else None,
        "min_containment": min_containment,
        "window": ORPHAN_CHECK_SAMPLE,
        "rows": rows,
    }


def summarize(items: list[dict], now: datetime | None = None) -> dict:
    observations, raw_facts, referenced, orphan_entries = split_memories(items)

    total = len(observations)
    tagless = sum(1 for entry in observations if not (entry.get("tags") or []))
    single = sum(1 for entry in observations if int(entry.get("proof_count") or 0) == 1)
    merged = sum(1 for entry in observations if int(entry.get("proof_count") or 0) >= 2)

    orphans = len(orphan_entries)
    # Condensation row: share of raw facts that sit in at least one observation
    # and the mean number of proofs per observation. None without a population.
    referenced_pct = _pct(len(raw_facts) - orphans, len(raw_facts))
    avg_proofs = (
        round(sum(int(entry.get("proof_count") or 0) for entry in observations) / total, 2)
        if total else None
    )

    # Split the orphans by why they are unreferenced. Hindsight >= 0.10 merges
    # a losing fact's content into the surviving observation WITHOUT keeping
    # the losing fact's source_memory_ids reference, so a fact can be fully
    # processed (consolidated_at set) yet count as orphaned. That is a
    # bookkeeping artifact of upstream, not a backlog: the health rule
    # therefore gates on ``orphan_backlog`` only, while ``orphans`` keeps its
    # original total-unreferenced meaning for trend comparability.
    # Unparseable consolidated_at counts as backlog -- an unknown state must
    # not silently read as benign.
    orphan_backlog = sum(
        1 for entry in orphan_entries if parse_timestamp(entry.get("consolidated_at")) is None
    )
    orphan_consolidated = orphans - orphan_backlog

    def stamp(entry: dict) -> datetime | None:
        return parse_timestamp(entry.get("mentioned_at")) or parse_timestamp(entry.get("date"))

    # Backlog: how far the newest observation trails the newest raw fact.
    # Unmeasurable (no raw facts, no observations, no timestamps) is None, and a
    # negative gap is clamped to 0 -- an observation newer than the newest raw
    # fact is not "ahead of schedule", it is just not a backlog.
    fact_times = [t for t in (stamp(entry) for entry in raw_facts) if t is not None]
    obs_times = [t for t in (stamp(entry) for entry in observations) if t is not None]
    lag_hours = None
    if fact_times and obs_times:
        lag_hours = round(max(0.0, (max(fact_times) - max(obs_times)).total_seconds() / 3600.0), 1)

    # Throughput: LAG stays near zero as long as ANY recent fact got consolidated,
    # so on its own it cannot show whether consolidation is running. Counting the
    # consolidated_at stamps inside the window does, and splitting them by whether
    # a surviving reference exists shows how much of it the card can see.
    moment = now or datetime.now(timezone.utc)
    recent_consolidated = []
    newest_consolidated = None
    for entry in raw_facts:
        consolidated_at = parse_timestamp(entry.get("consolidated_at"))
        if consolidated_at is None:
            continue
        if newest_consolidated is None or consolidated_at > newest_consolidated:
            newest_consolidated = consolidated_at
        if (moment - consolidated_at).total_seconds() <= CONSOLIDATED_WINDOW_HOURS * 3600.0:
            recent_consolidated.append(entry)
    consolidated_recent = len(recent_consolidated) if raw_facts else None
    consolidated_newest_hours = (
        round(max(0.0, (moment - newest_consolidated).total_seconds() / 3600.0), 1)
        if newest_consolidated is not None
        else None
    )
    consolidated_recent_unreferenced_pct = (
        _pct(
            sum(1 for entry in recent_consolidated if str(entry.get("id") or "") not in referenced),
            len(recent_consolidated),
        )
        if recent_consolidated
        else None
    )

    audit = audit_orphans(orphan_entries, observations)

    return {
        "observations": total,
        "raw_facts": len(raw_facts),
        "tagless": tagless,
        "tagless_pct": _pct(tagless, total),
        "single_proof": single,
        "single_proof_pct": _pct(single, total),
        "merged": merged,
        "merge_pct": _pct(merged, total),
        "referenced_pct": referenced_pct,
        "avg_proofs": avg_proofs,
        "orphans": orphans,
        "orphan_backlog": orphan_backlog,
        "orphan_consolidated": orphan_consolidated,
        "lag_hours": lag_hours,
        "consolidated_recent": consolidated_recent,
        "consolidated_recent_unreferenced_pct": consolidated_recent_unreferenced_pct,
        "consolidated_newest_hours": consolidated_newest_hours,
        "orphan_check_sample": audit["checked"],
        "orphan_check_skipped": audit["skipped"],
        "orphan_check_verbatim": audit["verbatim"],
        "orphan_check_covered": audit["covered"],
        "orphan_check_median_containment": audit["median_containment"],
        "thresholds": {
            "merge_target_pct": MERGE_TARGET_PCT,
            "merge_floor_pct": MERGE_FLOOR_PCT,
            "lag_ok_hours": LAG_OK_HOURS,
            "untagged_share_warn_pct": UNTAGGED_SHARE_WARN_PCT,
            "consolidated_window_hours": CONSOLIDATED_WINDOW_HOURS,
            "orphan_check_min_containment_pct": ORPHAN_CHECK_MIN_CONTAINMENT_PCT,
        },
    }


def orphan_audit_report(args: list[str]) -> int:
    """Print the content-trace audit with the sampled rows attached.

    ``main()`` ships the same numbers on every poll; this form exists to look at
    WHICH unreferenced facts left no trace, so it is the one to run daily or when
    the card's median moves.
    """
    sample_size = ORPHAN_CHECK_SAMPLE
    if "--sample" in args:
        index = args.index("--sample")
        if index + 1 < len(args):
            try:
                sample_size = max(1, int(args[index + 1]))
            except ValueError:
                sample_size = ORPHAN_CHECK_SAMPLE

    items, reason = collect_bank(API, BANK)
    if items is None:
        print(json.dumps({"error": reason}, separators=(",", ":")))
        return 1
    observations, raw_facts, _, orphan_entries = split_memories(items)
    report = audit_orphans(orphan_entries, observations, sample_size=sample_size)
    report["bank"] = BANK
    report["orphans"] = len(orphan_entries)
    report["raw_facts"] = len(raw_facts)
    print(json.dumps(report, separators=(",", ":"), ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--orphan-audit" in args:
        return orphan_audit_report(args)

    items, reason = collect_bank(API, BANK)
    if items is None:
        # Explicit drift signal, mirroring the other helpers: an unreachable API
        # or a bank that could not be read whole resets the card instead of
        # leaving stale -- or first-page-only -- values on screen.
        print(json.dumps({"error": reason}, separators=(",", ":")))
        return 1
    payload = summarize(items)
    payload["bank"] = BANK

    # Scope stats are the fragmentation signal; they are optional so a broken
    # scope endpoint degrades the card detail instead of blanking it entirely.
    scope_stats = collect_scope_stats(API, BANK)
    if scope_stats is not None:
        payload.update(scope_stats)
    else:
        payload["scope_total"] = None

    print(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
