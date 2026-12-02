"""Stage 2 of docs/BACKEND.md: how long tickets take, learned from finished tickets.

Training (app/train.py) compares candidate models for the median (P50) and the 90th
percentile (P90) of a ticket's actual days and keeps the best one: gradient-boosted trees
("gbr") or a linear model on log days ("loglinear"). Either is stored as plain JSON in
`model_versions`, so predicting needs only this file: no scikit-learn or numpy at runtime,
which keeps the API small enough for Lambda.

An idea's effort is the longest chain of its tickets through the "after" links (the
critical path), once with P50 days and once with P90 days. Using P90 for every ticket on the
chain is deliberately cautious: it is a "could take this long" figure, not a forecast.
"""

import math
from typing import Any

from sqlalchemy import Connection, select

from app.tables import model_versions

AREAS = ("Frontend", "Backend", "Database", "Data platform", "Data pipeline", "STG", "QA", "Prod")
PRIORITY_RANK = {"low": 0, "medium": 1, "major": 2}
FEATURES = (
    *(f"area={a}" for a in AREAS),
    "priority",
    "columns_read",
    "sources_read",
    "after",
    "title_words",
    "reads_migrating",
)
DAYS_PER_WEEK = 5


def features(t: dict[str, Any]) -> list[float]:
    """One row for the model. `t` uses the history shape (see app/ticket_history.py)."""
    return [
        *(1.0 if t["area"] == a else 0.0 for a in AREAS),
        float(PRIORITY_RANK[t["priority"]]),
        float(t["columnsRead"]),
        float(t["sourcesRead"]),
        float(t["after"]),
        float(len(t["title"].split())),
        1.0 if t["readsMigrating"] else 0.0,
    ]


def ticket_shape(t: dict[str, Any], migrating: set[str]) -> dict[str, Any]:
    """A drafted ticket (frontend TicketDraft shape) in the history shape the model knows."""
    uses = t.get("uses", [])
    return {
        "area": t["area"],
        "priority": t["priority"],
        "title": t["title"],
        "columnsRead": sum(len(u["columns"]) for u in uses),
        "sourcesRead": len({u["source"] for u in uses}),
        "readsMigrating": any(u["source"] in migrating for u in uses),
        "after": len(t.get("after") or []),
    }


def _tree_value(tree: dict[str, list], x: list[float]) -> float:
    node = 0
    left, right, feature, threshold = tree["left"], tree["right"], tree["feature"], tree["threshold"]
    while left[node] != -1:
        node = left[node] if x[feature[node]] <= threshold[node] else right[node]
    return tree["value"][node]


def predict(part: dict[str, Any], x: list[float], kind: str = "gbr") -> float:
    """One quantile's prediction for one row. Matches scikit-learn's predict for the same model."""
    if kind == "loglinear":
        return math.exp(part["intercept"] + sum(c * v for c, v in zip(part["coef"], x, strict=True)))
    return part["init"] + part["learningRate"] * sum(_tree_value(t, x) for t in part["trees"])


def ticket_days(model: dict[str, Any], shaped: dict[str, Any]) -> tuple[float, float]:
    x = features(shaped)
    kind = model.get("kind", "gbr")
    p50 = max(0.5, predict(model["p50"], x, kind))
    p90 = max(p50, predict(model["p90"], x, kind))  # quantiles can cross for odd inputs; keep P90 ≥ P50
    return round(p50, 1), round(p90, 1)


def critical_path(days: dict[str, float], after: dict[str, list[str]]) -> float:
    """Longest chain of `days` through the "after" links (a ticket starts when all it waits on finish)."""
    finish: dict[str, float] = {}

    def done(tid: str) -> float:
        if tid not in finish:
            finish[tid] = days.get(tid, 0.0) + max(
                (done(d) for d in after.get(tid, []) if d in days), default=0.0
            )
        return finish[tid]

    return max((done(t) for t in days), default=0.0)


def weeks(days: float) -> float:
    """Working days to weeks, to the nearest half week (at least half a week)."""
    return max(0.5, round(days / DAYS_PER_WEEK * 2) / 2)


def estimate_effort(
    model: dict[str, Any], tickets: list[dict[str, Any]], sources: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """P50 / P90 weeks for an idea's drafted tickets, with each ticket's predicted days.

    None when there is nothing to build yet (only the Idea ticket).
    """
    migrating = {s["id"] for s in sources if s.get("migratingTo")}
    per_ticket = []
    for t in tickets:
        if t["area"] == "Idea":
            continue
        p50, p90 = ticket_days(model, ticket_shape(t, migrating))
        per_ticket.append({"id": t["id"], "p50Days": p50, "p90Days": p90})
    if not per_ticket:
        return None
    after = {t["id"]: t.get("after") or [] for t in tickets}
    p50_days = critical_path({t["id"]: t["p50Days"] for t in per_ticket}, after)
    p90_days = critical_path({t["id"]: t["p90Days"] for t in per_ticket}, after)
    return {
        "p50Weeks": weeks(p50_days),
        "p90Weeks": max(weeks(p50_days), weeks(p90_days)),
        "tickets": per_ticket,
    }


def active_model(conn: Connection) -> tuple[str, dict[str, Any]] | None:
    """The newest promoted effort model, or None (evaluations then fall back to past projects' weeks)."""
    row = conn.execute(
        select(model_versions.c.version, model_versions.c.model)
        .where(model_versions.c.name == "effort", model_versions.c.promoted)
        .order_by(model_versions.c.id.desc())
        .limit(1)
    ).first()
    return (row.version, row.model) if row else None
