"""The observation diagnostics remain available to CLI consumers only."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).parents[1]
MODULE = ROOT / "contents/code/hindsight_observation_health.py"
spec = importlib.util.spec_from_file_location("hindsight_observation_health_condense", MODULE)
assert spec and spec.loader
health = cast(Any, importlib.util.module_from_spec(spec))
sys.modules[spec.name] = health
spec.loader.exec_module(health)


def _obs(proof: int, sources: list[str]) -> dict:
    return {"fact_type": "observation", "proof_count": proof, "tags": [], "source_memory_ids": sources}


def _fact(oid: str) -> dict:
    return {"id": oid, "fact_type": "world", "tags": []}


def test_helper_reports_referenced_share_and_average_proofs():
    items = [_obs(1, ["f1"]), _obs(3, ["f2", "f3"]), _fact("f1"), _fact("f2"), _fact("f3"), _fact("f4")]
    payload = health.summarize(items)
    # 3 of 4 raw facts sit in an observation; proofs (1 + 3) / 2 = 2.0
    assert payload["referenced_pct"] == 75.0
    assert payload["avg_proofs"] == 2.0


def test_helper_reports_null_instead_of_zero_without_a_population():
    payload = health.summarize([])
    assert payload["referenced_pct"] is None
    assert payload["avg_proofs"] is None
