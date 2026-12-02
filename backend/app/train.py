"""Train the effort model on finished tickets and register it.

    uv run --group train python -m app.train

Fits gradient-boosted quantile regression (scikit-learn) for P50 and P90 days, scores it on
held-out past projects against a simple baseline (each area's median and 90th percentile),
and stores it in `model_versions`. It is promoted, and so used by evaluations, only when it
beats the baseline on both quantiles. Needs the `train` dependency group; the API doesn't.
"""

import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Engine, func, insert, select

from app import events
from app.effort import AREAS, FEATURES, features
from app.tables import model_versions, past_tickets

HOLDOUT_EVERY = 5  # every 5th past project is held out: tickets of one project never straddle the split
PARAMS = {
    "n_estimators": 200,
    "max_depth": 3,
    "learning_rate": 0.05,
    "min_samples_leaf": 10,
    "random_state": 0,
}


def load_history(conn: Connection) -> list[dict[str, Any]]:
    rows = conn.execute(select(past_tickets).order_by(past_tickets.c.id)).all()
    return [
        {
            "id": r.id,
            "project": r.project,
            "area": r.area,
            "priority": r.priority,
            "title": r.title,
            "columnsRead": r.columns_read,
            "sourcesRead": r.sources_read,
            "readsMigrating": r.reads_migrating,
            "after": r.after_count,
            "actualDays": float(r.actual_days),
        }
        for r in rows
    ]


def held_out(project: str) -> bool:
    return int(project.split("-")[1]) % HOLDOUT_EVERY == 0


def pinball(y: list[float], pred: list[float], q: float) -> float:
    """Quantile loss: the fair score for a P50 or P90 estimate (lower is better)."""
    return sum(max(q * (a - p), (q - 1) * (a - p)) for a, p in zip(y, pred, strict=True)) / len(y)


def quantile(values: list[float], q: float) -> float:
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def export(model: Any) -> dict[str, Any]:
    """The fitted trees as plain lists, for app.effort.predict."""
    trees = []
    for est in model.estimators_[:, 0]:
        t = est.tree_
        trees.append(
            {
                "left": t.children_left.tolist(),
                "right": t.children_right.tolist(),
                "feature": t.feature.tolist(),
                "threshold": [round(v, 6) for v in t.threshold.tolist()],
                "value": [round(v, 6) for v in t.value[:, 0, 0].tolist()],
            }
        )
    return {"init": float(model.init_.constant_[0][0]), "learningRate": model.learning_rate, "trees": trees}


def train(engine: Engine, *, now: datetime | None = None) -> dict[str, Any]:
    from sklearn.ensemble import GradientBoostingRegressor  # train group only

    with engine.connect() as conn:
        history = load_history(conn)
    if len(history) < 200:
        raise RuntimeError(
            f"Only {len(history)} finished tickets; load the history first (python -m app.seed)."
        )
    train_rows = [t for t in history if not held_out(t["project"])]
    test_rows = [t for t in history if held_out(t["project"])]
    x_train, y_train = [features(t) for t in train_rows], [t["actualDays"] for t in train_rows]
    x_test, y_test = [features(t) for t in test_rows], [t["actualDays"] for t in test_rows]

    exported, metrics = {}, {"trainRows": len(train_rows), "testRows": len(test_rows)}
    for name, q in (("p50", 0.5), ("p90", 0.9)):
        model = GradientBoostingRegressor(loss="quantile", alpha=q, **PARAMS).fit(x_train, y_train)
        exported[name] = export(model)
        pred = model.predict(x_test).tolist()
        by_area = {a: quantile([t["actualDays"] for t in train_rows if t["area"] == a], q) for a in AREAS}
        base = [by_area[t["area"]] for t in test_rows]
        metrics[name] = {
            "model": round(pinball(y_test, pred, q), 4),
            "baseline": round(pinball(y_test, base, q), 4),
        }
        if name == "p90":
            metrics["p90Coverage"] = round(
                sum(a <= p for a, p in zip(y_test, pred, strict=True)) / len(y_test), 3
            )
        if name == "p50":
            metrics["p50MaeDays"] = round(
                sum(abs(a - p) for a, p in zip(y_test, pred, strict=True)) / len(y_test), 2
            )

    promoted = all(metrics[n]["model"] < metrics[n]["baseline"] for n in ("p50", "p90"))
    now = now or datetime.now(UTC)
    with engine.begin() as conn:
        n = conn.execute(select(func.count()).select_from(model_versions)).scalar_one() + 1
        version = f"effort-gbr-{now:%Y%m%d}-{n}"
        conn.execute(
            insert(model_versions).values(
                name="effort",
                version=version,
                trained_at=now,
                rows=len(history),
                metrics=metrics,
                promoted=promoted,
                model={"features": list(FEATURES), **exported},
            )
        )
        better = round(100 * (1 - metrics["p50"]["model"] / metrics["p50"]["baseline"]))
        events.log(
            conn,
            "system",
            "model.trained",
            f"Trained effort model {version} on {len(train_rows)} finished tickets; on {len(test_rows)} held-out "
            f"tickets its P50 error is {better}% lower than the per-area baseline and "
            f"{round(metrics['p90Coverage'] * 100)}% finished within P90. "
            + (
                "Promoted: new evaluations use it."
                if promoted
                else "Not promoted: it didn't beat the baseline."
            ),
            subject_type="model",
            subject_id=version,
        )
    return {"version": version, "promoted": promoted, "metrics": metrics}


def main() -> None:
    from app.db import get_engine

    result = train(get_engine())
    print(result)
    sys.exit(0 if result["promoted"] else 1)


if __name__ == "__main__":
    main()
