"""Estimate an idea's revenue range, effort and feasibility from similar past projects.

A port of src/evaluate.ts (the rules the decision card uses today). Both are tested against
seed/evaluate-cases.json, so the card in the browser and the evaluation the server stores
always agree. Data uses the camelCase dict shapes of the API and seed files.

Revenue (stage 3 of docs/BACKEND.md) is a similarity-weighted range over the similar shipped
projects, widened when they disagree or are few. Effort comes from the past projects' weeks,
unless the server passes the effort model's P50 / P90 weeks for the idea's tickets (stage 2).
Stage 1 (text-embedding similarity) will replace the tag overlap here.
"""

import math
from typing import Any

MODEL_VERSION = "rules-v2"  # stored with each evaluation, so an estimate can be explained later
MIN_ANNUAL_REVENUE = 50_000  # ideas whose best case earns less per year are recommended to pass
SIMILARITY_THRESHOLD = 0.25
FEW_MARGIN = 0.25  # one project alone gets ±25% on top of the spread; three equal ones about ±14%
LEVELS = ("High", "Medium", "Low")


def js_round(x: float) -> int:
    """JavaScript's Math.round (halves round up). Python's round() rounds halves to even."""
    return math.floor(x + 0.5)


def jaccard(a: list[str], b: list[str]) -> float:
    shared = sum(1 for t in a if t in set(b))
    return shared / len(set(a) | set(b))


def format_usd(n: int) -> str:
    if n == 0:
        return "$0"
    return f"${js_round(n / 1000)}k" if n >= 1000 else f"${n}"


def _plain_sum(values: list[float]) -> float:
    """Left-to-right float addition, like JavaScript's reduce. (Python 3.12's sum() compensates
    rounding error, which can differ from JavaScript in the last bit.)"""
    total = 0.0
    for v in values:
        total += v
    return total


def revenue_range(similar: list[dict[str, Any]]) -> dict[str, int]:
    """Similarity-weighted mean, ± the weighted spread plus a margin that grows as fewer projects count.

    Kept in step with src/evaluate.ts: same order of operations, so both give identical numbers.
    """
    w = [s["score"] for s in similar]
    r = [s["project"]["annualRevenue"] for s in similar]
    total = _plain_sum(w)
    mean = _plain_sum([wi * ri for wi, ri in zip(w, r, strict=True)]) / total
    spread = math.sqrt(
        _plain_sum([wi * ((ri - mean) * (ri - mean)) for wi, ri in zip(w, r, strict=True)]) / total
    )
    effective_n = (total * total) / _plain_sum([wi * wi for wi in w])
    half = spread + (mean * FEW_MARGIN) / math.sqrt(effective_n)
    return {"low": js_round(max(0, mean - half) / 1000) * 1000, "high": js_round((mean + half) / 1000) * 1000}


def evaluate_idea(
    idea: dict[str, Any],
    history: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    confirmed: list[bool],
    effort: dict[str, float] | None = None,
) -> dict[str, Any]:
    """`effort`: the effort model's {"p50Weeks", "p90Weeks"} for this idea's tickets, when the server has one."""
    scored = sorted(
        (
            {"project": p, "score": jaccard(idea["tags"], p["tags"])}
            for p in history
            if jaccard(idea["tags"], p["tags"]) >= SIMILARITY_THRESHOLD
        ),
        key=lambda s: -s["score"],  # sorted() is stable, like Array.prototype.sort
    )
    shipped = [s for s in scored if s["project"]["outcome"] == "shipped"][:3]
    cancelled = [s for s in scored if s["project"]["outcome"] == "cancelled"]

    risks: list[str] = []
    drop = 0
    uses = [u for t in idea["tickets"] for u in t["uses"]]
    for src in sources:
        mine = [u for u in uses if u["source"] == src["id"]]
        if not mine:
            continue
        if src.get("migratingTo"):
            risks.append(f"{src['name']} is being migrated from {src['system']} to {src['migratingTo']}")
            drop = max(drop, 1)
        # Columns the plan reads that no longer exist (an upstream team removed or renamed them).
        read = list(dict.fromkeys(c for u in mine for c in u["columns"]))
        missing = [c for c in read if c not in src["columns"]]
        if missing:
            risks.append(
                f"{src['name']} no longer has {', '.join(missing)}; "
                f"the plan reads {'them' if len(missing) > 1 else 'it'}"
            )
            drop = 2
    if cancelled:
        risks.append(
            f"Similar project cancelled before: {', '.join(c['project']['name'] for c in cancelled)}"
        )
        drop = min(drop + 1, 2)
    feasibility = LEVELS[min(drop, 2)]

    if len(shipped) < 2:
        return {
            "similar": shipped,
            "revenue": None,
            "weeks": effort["p50Weeks"] if effort else None,
            "weeksP90": effort["p90Weeks"] if effort else None,
            "feasibility": feasibility,
            "risks": risks,
            "recommendation": "insufficient",
            "reason": "Fewer than 2 similar shipped projects. The PM needs to add customer demand data "
            "before an estimate is useful.",
        }

    revenue = revenue_range(shipped)
    weeks = (
        effort["p50Weeks"] if effort else js_round(sum(s["project"]["weeks"] for s in shipped) / len(shipped))
    )
    unconfirmed = [a for i, a in enumerate(idea["assumptions"]) if not (i < len(confirmed) and confirmed[i])]

    if revenue["high"] < MIN_ANNUAL_REVENUE:
        recommendation = "pass"
        reason = (
            f"Similar projects point to {format_usd(revenue['low'])}–{format_usd(revenue['high'])} a year, "
            f"below the {format_usd(MIN_ANNUAL_REVENUE)} bar for about {weeks:g} engineering weeks."
        )
    elif feasibility == "Low":
        recommendation = "validate"
        reason = "Revenue looks worth it, but technical risk is high. Resolve the risks first."
    elif unconfirmed:
        n = len(unconfirmed)
        recommendation = "validate"
        reason = (
            f"Revenue looks worth it. {n} assumption{'s' if n > 1 else ''} "
            f"still need{'' if n > 1 else 's'} an owner to confirm."
        )
    else:
        recommendation = "go"
        reason = "Revenue clears the bar and all assumptions are confirmed."

    return {
        "similar": shipped,
        "revenue": revenue,
        "weeks": weeks,
        "weeksP90": effort["p90Weeks"] if effort else None,
        "feasibility": feasibility,
        "risks": risks,
        "recommendation": recommendation,
        "reason": reason,
    }
