"""The server's evaluation must match the decision card in the browser: both run the same cases."""

import json

import pytest

from app.config import REPO_ROOT
from app.evaluate import evaluate_idea, format_usd, js_round
from app.seed import load_seed
from app.watcher import apply_upstream

SEED = load_seed()
SHARED = json.loads((REPO_ROOT / "seed" / "evaluate-cases.json").read_text())
IDEAS = {
    i["id"]: i for i in json.loads((REPO_ROOT / "seed" / "ideas.json").read_text()) + SHARED["extraIdeas"]
}
DROP = next(
    a for a in json.loads((REPO_ROOT / "seed" / "upstream.json").read_text()) if a["id"] == "drop-feature"
)
CATALOGS = {"seed": SEED["sources"], "drop-feature": apply_upstream(DROP["op"], SEED["sources"])}


@pytest.mark.parametrize(
    "case",
    SHARED["cases"],
    ids=[
        f"{c['idea']}-{c['catalog']}-{len(c['confirmed'])}{'-effort' if 'effort' in c else ''}"
        for c in SHARED["cases"]
    ],
)
def test_shared_case(case):
    ev = evaluate_idea(
        IDEAS[case["idea"]], SEED["history"], CATALOGS[case["catalog"]], case["confirmed"], case.get("effort")
    )
    ev["similar"] = [{"project": s["project"]["id"], "score": s["score"]} for s in ev["similar"]]
    assert ev == case["evaluation"]


def test_rounding_matches_javascript():
    # Math.round(2.5) is 3 in JavaScript; Python's round(2.5) is 2.
    assert js_round(2.5) == 3 and js_round(3.5) == 4 and js_round(-0.5) == 0
    assert format_usd(12_500) == "$13k" and format_usd(0) == "$0" and format_usd(999) == "$999"
