"""The server watcher must agree with the browser watcher: both run seed/watcher-cases.json."""

import json

import pytest

from app.config import REPO_ROOT
from app.seed import load_seed
from app.watcher import analyze_impact, apply_upstream, diff_sources

SEED = load_seed()
ACTIONS = {a["id"]: a for a in json.loads((REPO_ROOT / "seed" / "upstream.json").read_text())}
CASES = json.loads((REPO_ROOT / "seed" / "watcher-cases.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=[c["action"] for c in CASES])
def test_shared_case(case):
    nxt = apply_upstream(ACTIONS[case["action"]]["op"], SEED["sources"])
    by_id = {s["id"]: s for s in nxt}
    got = [
        {"change": change, **analyze_impact(change, SEED["tickets"], by_id[change["sourceId"]])}
        for change in diff_sources(SEED["sources"], nxt)
    ]
    # Same keys as the TS output; JSON key order doesn't matter for equality.
    assert got == case["changes"]


def test_no_change_finds_nothing():
    assert diff_sources(SEED["sources"], SEED["sources"]) == []


def test_apply_upstream_leaves_the_input_untouched():
    before = json.dumps(SEED["sources"])
    apply_upstream(ACTIONS["rename-amount"]["op"], SEED["sources"])
    assert json.dumps(SEED["sources"]) == before


def test_two_columns_swapped_are_a_drop_and_an_add_not_a_rename():
    src = SEED["sources"][0]
    nxt = [{**src, "columns": [c for c in src["columns"] if c != "status"] + ["state"]}, *SEED["sources"][1:]]
    kinds = [c["kind"] for c in diff_sources(SEED["sources"], nxt)]
    assert kinds == ["column_dropped", "column_added"]
