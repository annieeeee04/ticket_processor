"""Train the effort model on finished tickets, compare it with simpler models, register the best.

    uv run python -m app.train

Three candidates predict each ticket's P50 and P90 days:

- **baseline**: each area's median and 90th percentile. No learning; the bar to beat.
- **loglinear**: linear quantile regression on log days (each feature multiplies the time).
- **gbr**: gradient-boosted quantile regression trees (can learn interactions).

They are trained on older projects and scored on the newest ones (a time-based split, as if
trained in the past and used afterwards). A learned model is promoted, and so used by
evaluations, only if it beats the baseline on both quantiles. Between the two, the lower loss
wins, unless the simpler one (loglinear) is within 2%: then the simpler one is kept, since it is
easier to explain and less likely to be fitting noise. Pinball loss decides; the other numbers are there to explain it:

- ticket level: MAE in days, PRED(25) (share of P50 estimates within ±25% of the actual),
  P90 coverage (share that finished within P90; should be about 90%), and R² for reference only;
- project level, which is what a PM decides on: the critical path through each held-out
  project's tickets, estimated vs actual: MAE in weeks, PRED(25) and P90 coverage.

Needs the `train` dependency group (scikit-learn); the API doesn't.
"""

import math
import sys
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Engine, func, insert, select

from app import events
from app.effort import AREAS, DAYS_PER_WEEK, FEATURES, critical_path, features, predict
from app.tables import model_versions, past_tickets

TEST_SHARE = 0.2  # the newest 20% of projects are held out
GBR_PARAMS = {
    "n_estimators": 200,
    "max_depth": 3,
    "learning_rate": 0.05,
    "min_samples_leaf": 10,
    "random_state": 0,
}
CANDIDATES = ("baseline", "loglinear", "gbr")  # simplest first
SIMPLER_WITHIN = 0.02  # a simpler model this close to the best one is preferred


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
            "afterIds": list(r.after_ids),
            "finishedOn": r.finished_on.isoformat(),
            "actualDays": float(r.actual_days),
        }
        for r in rows
    ]


def time_split(history: list[dict[str, Any]]) -> tuple[list[dict], list[dict], str]:
    """Older projects train, the newest TEST_SHARE of projects test. Returns (train, test, first test date)."""
    finished = sorted({(t["finishedOn"], t["project"]) for t in history})
    cut = finished[int(len(finished) * (1 - TEST_SHARE))]
    test_projects = {p for d, p in finished if (d, p) >= cut}
    train = [t for t in history if t["project"] not in test_projects]
    test = [t for t in history if t["project"] in test_projects]
    return train, test, cut[0]


# ── Metrics ─────────────────────────────────────────────────────────────────────


def pinball(y: list[float], pred: list[float], q: float) -> float:
    """Quantile loss: the fair score for a P50 or P90 estimate (lower is better)."""
    return sum(max(q * (a - p), (q - 1) * (a - p)) for a, p in zip(y, pred, strict=True)) / len(y)


def mae(y: list[float], pred: list[float]) -> float:
    return sum(abs(a - p) for a, p in zip(y, pred, strict=True)) / len(y)


def pred25(y: list[float], pred: list[float]) -> float:
    """PRED(25): share of estimates within ±25% of the actual (a classic software-estimation metric)."""
    return sum(abs(p - a) <= 0.25 * a for a, p in zip(y, pred, strict=True)) / len(y)


def coverage(y: list[float], upper: list[float]) -> float:
    return sum(a <= u for a, u in zip(y, upper, strict=True)) / len(y)


def r2(y: list[float], pred: list[float]) -> float:
    """For reference only: it compares with predicting the overall mean, which is a weak bar."""
    mean = sum(y) / len(y)
    return 1 - sum((a - p) ** 2 for a, p in zip(y, pred, strict=True)) / sum((a - mean) ** 2 for a in y)


def quantile(values: list[float], q: float) -> float:
    s = sorted(values)
    pos = (len(s) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


# ── Candidates ──────────────────────────────────────────────────────────────────


def export(model: Any) -> dict[str, Any]:
    """Fitted gradient-boosted trees as plain lists, for app.effort.predict."""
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


def fit(kind: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Fit one candidate for both quantiles; returns the stored (JSON) form."""
    from sklearn.ensemble import GradientBoostingRegressor  # train group only
    from sklearn.linear_model import QuantileRegressor

    x, y = [features(t) for t in rows], [t["actualDays"] for t in rows]
    out: dict[str, Any] = {"kind": kind, "features": list(FEATURES)}
    for name, q in (("p50", 0.5), ("p90", 0.9)):
        if kind == "baseline":
            out[name] = {a: quantile([t["actualDays"] for t in rows if t["area"] == a], q) for a in AREAS}
        elif kind == "loglinear":
            m = QuantileRegressor(quantile=q, alpha=0.0, solver="highs").fit(x, [math.log(v) for v in y])
            out[name] = {"intercept": float(m.intercept_), "coef": [round(c, 8) for c in m.coef_.tolist()]}
        else:
            out[name] = export(GradientBoostingRegressor(loss="quantile", alpha=q, **GBR_PARAMS).fit(x, y))
    return out


def predict_days(model: dict[str, Any], t: dict[str, Any], name: str) -> float:
    if model["kind"] == "baseline":
        return model[name][t["area"]]
    return predict(model[name], features(t), model["kind"])


def score(model: dict[str, Any], test: list[dict[str, Any]]) -> dict[str, Any]:
    y = [t["actualDays"] for t in test]
    p50 = [max(0.5, predict_days(model, t, "p50")) for t in test]
    p90 = [max(a, predict_days(model, t, "p90")) for a, t in zip(p50, test, strict=True)]

    by_project: dict[str, list[int]] = {}
    for i, t in enumerate(test):
        by_project.setdefault(t["project"], []).append(i)
    actual_w, p50_w, p90_w = [], [], []
    for idx in by_project.values():
        after = {test[i]["id"]: test[i]["afterIds"] for i in idx}
        for series, out in ((y, actual_w), (p50, p50_w), (p90, p90_w)):
            out.append(critical_path({test[i]["id"]: series[i] for i in idx}, after) / DAYS_PER_WEEK)

    return {
        "pinballP50": round(pinball(y, p50, 0.5), 4),
        "pinballP90": round(pinball(y, p90, 0.9), 4),
        "maeDays": round(mae(y, p50), 2),
        "pred25": round(pred25(y, p50), 3),
        "p90Coverage": round(coverage(y, p90), 3),
        "r2": round(r2(y, p50), 3),
        "project": {
            "maeWeeks": round(mae(actual_w, p50_w), 2),
            "pred25": round(pred25(actual_w, p50_w), 3),
            "p90Coverage": round(coverage(actual_w, p90_w), 3),
        },
    }


# ── Training run ────────────────────────────────────────────────────────────────


def train(
    engine: Engine, *, now: datetime | None = None, candidates: tuple[str, ...] = CANDIDATES
) -> dict[str, Any]:
    with engine.connect() as conn:
        history = load_history(conn)
    if len(history) < 200:
        raise RuntimeError(
            f"Only {len(history)} finished tickets; load the history first (python -m app.seed)."
        )
    train_rows, test_rows, test_from = time_split(history)
    models = {kind: fit(kind, train_rows) for kind in ("baseline", *candidates) if kind in CANDIDATES}
    scores = {kind: score(m, test_rows) for kind, m in models.items()}

    base = scores["baseline"]
    beats = [
        k
        for k in models
        if k != "baseline"
        and scores[k]["pinballP50"] < base["pinballP50"]
        and scores[k]["pinballP90"] < base["pinballP90"]
    ]

    def loss(k: str) -> float:  # both quantiles, each relative to the baseline
        return scores[k]["pinballP50"] / base["pinballP50"] + scores[k]["pinballP90"] / base["pinballP90"]

    chosen = None
    if beats:
        lowest = min(loss(k) for k in beats)
        chosen = next(k for k in CANDIDATES if k in beats and loss(k) <= lowest * (1 + SIMPLER_WITHIN))
    best = chosen or min((k for k in models if k != "baseline"), key=lambda k: scores[k]["pinballP50"])
    metrics = {
        "split": {
            "kind": "time",
            "testFrom": test_from,
            "trainRows": len(train_rows),
            "testRows": len(test_rows),
            "testProjects": len({t["project"] for t in test_rows}),
        },
        "candidates": scores,
        "chosen": chosen,
        # The stored model's headline numbers (kept flat for the log and older readers).
        "p50": {"model": scores[best]["pinballP50"], "baseline": base["pinballP50"]},
        "p90": {"model": scores[best]["pinballP90"], "baseline": base["pinballP90"]},
        "p90Coverage": scores[best]["p90Coverage"],
        "p50MaeDays": scores[best]["maeDays"],
    }
    promoted = chosen is not None

    now = now or datetime.now(UTC)
    with engine.begin() as conn:
        n = conn.execute(select(func.count()).select_from(model_versions)).scalar_one() + 1
        version = f"effort-{best}-{now:%Y%m%d}-{n}"
        conn.execute(
            insert(model_versions).values(
                name="effort",
                version=version,
                trained_at=now,
                rows=len(history),
                metrics=metrics,
                promoted=promoted,
                model=models[best],
            )
        )
        s = scores[best]
        better = round(100 * (1 - s["pinballP50"] / base["pinballP50"]))
        events.log(
            conn,
            "system",
            "model.trained",
            f"Compared {', '.join(models)} on the newest {metrics['split']['testProjects']} projects "
            f"(trained on the {len(train_rows)} tickets before {test_from}). Best: {best}, P50 loss "
            f"{better}% lower than the per-area baseline; projects: off by {s['project']['maeWeeks']} weeks "
            f"on average, {round(s['project']['p90Coverage'] * 100)}% finished within the P90 estimate. "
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
    print(result["version"], "promoted" if result["promoted"] else "NOT promoted")
    for kind, s in result["metrics"]["candidates"].items():
        print(f"  {kind:10} {s}")
    sys.exit(0 if result["promoted"] else 1)


if __name__ == "__main__":
    main()
