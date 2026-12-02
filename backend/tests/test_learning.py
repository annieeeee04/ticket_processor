"""Milestone 5: the effort model learns from finished tickets, and evaluations use it."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from app import effort
from app.config import settings
from app.seed import load_seed, seed
from app.tables import model_versions, past_tickets
from app.ticket_history import generate

sklearn = pytest.importorskip("sklearn", reason="training needs the train group: uv sync --group train")
from app.train import export, held_out, load_history, train  # noqa: E402


@pytest.fixture(scope="module")
def trained(engine: Engine) -> Iterator[dict]:
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
    yield train(engine)
    with engine.begin() as conn:  # other test modules expect no model (rules only)
        conn.execute(model_versions.delete())


@pytest.fixture
def demo(engine: Engine, client: TestClient, trained: dict, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "demo_writes", True)
    monkeypatch.setattr(settings, "slack_webhook_url", "")
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
    yield client


# ── The history ─────────────────────────────────────────────────────────────────


def test_history_is_deterministic_and_seeded(engine: Engine, trained: dict):
    first, again = generate(), generate()
    assert first == again and 1500 < len(first) < 2500
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(past_tickets)).scalar_one() == len(first)
    # Every project ends STG -> QA -> Prod, like the team workflow.
    project = [t for t in first if t["project"] == "P-001"]
    assert [t["area"] for t in project[-3:]] == ["STG", "QA", "Prod"]


def test_holdout_keeps_each_project_on_one_side(engine: Engine, trained: dict):
    with engine.connect() as conn:
        history = load_history(conn)
    for project in {t["project"] for t in history}:
        sides = {held_out(t["project"]) for t in history if t["project"] == project}
        assert len(sides) == 1
    assert trained["metrics"]["testRows"] > 300


# ── Training ────────────────────────────────────────────────────────────────────


def test_model_beats_the_baseline_and_is_promoted(engine: Engine, trained: dict):
    m = trained["metrics"]
    assert trained["promoted"]
    assert m["p50"]["model"] < 0.9 * m["p50"]["baseline"]
    assert m["p90"]["model"] < m["p90"]["baseline"]
    assert 0.8 <= m["p90Coverage"] <= 0.97  # about 90% of held-out tickets finish within P90
    with engine.connect() as conn:
        version, model = effort.active_model(conn)
    assert version == trained["version"] and model["features"] == list(effort.FEATURES)


def test_pure_python_prediction_matches_sklearn(engine: Engine, trained: dict):
    from sklearn.ensemble import GradientBoostingRegressor

    with engine.connect() as conn:
        rows = load_history(conn)[:400]
    x, y = [effort.features(t) for t in rows], [t["actualDays"] for t in rows]
    fitted = GradientBoostingRegressor(loss="quantile", alpha=0.9, n_estimators=30, max_depth=3).fit(x, y)
    ours = export(fitted)
    for row, theirs in zip(x[:50], fitted.predict(x[:50]), strict=True):
        assert effort.predict(ours, row) == pytest.approx(theirs, abs=1e-3)


def test_a_model_that_loses_to_the_baseline_is_not_used(engine: Engine, trained: dict, monkeypatch):
    import app.train as training

    monkeypatch.setattr(training, "PARAMS", {**training.PARAMS, "n_estimators": 1, "learning_rate": 0.001})
    weak = training.train(engine)
    assert not weak["promoted"]
    with engine.connect() as conn:
        assert effort.active_model(conn)[0] == trained["version"]  # still the good one
        conn.execute(model_versions.delete().where(model_versions.c.version == weak["version"]))
        conn.commit()


# ── Using it ────────────────────────────────────────────────────────────────────


def test_critical_path_follows_the_after_links():
    days = {"A": 2.0, "B": 3.0, "C": 1.0, "D": 4.0}
    after = {"B": ["A"], "C": ["A"], "D": ["B", "C"]}
    assert effort.critical_path(days, after) == 9.0  # A -> B -> D
    assert effort.weeks(9.0) == 2.0 and effort.weeks(0.4) == 0.5 and effort.weeks(11.5) == 2.5


def test_heavier_tickets_take_longer(engine: Engine, trained: dict):
    with engine.connect() as conn:
        _, model = effort.active_model(conn)
    light = {
        "area": "Backend",
        "priority": "low",
        "title": "Add a flag",
        "columnsRead": 0,
        "sourcesRead": 0,
        "readsMigrating": False,
        "after": 0,
    }
    heavy = {
        **light,
        "priority": "major",
        "columnsRead": 8,
        "sourcesRead": 3,
        "readsMigrating": True,
        "after": 2,
    }
    light_days, heavy_days = effort.ticket_days(model, light), effort.ticket_days(model, heavy)
    assert heavy_days[0] > 1.5 * light_days[0]
    assert all(p90 >= p50 for p50, p90 in (light_days, heavy_days))


def test_evaluation_uses_the_effort_model(demo: TestClient, trained: dict):
    ev = demo.post("/api/ideas/usage-alerts/evaluate").json()
    assert ev["modelVersion"] == f"rules-v2 + {trained['version']}"
    est = ev["effort"]
    assert est["model"] == trained["version"]
    assert ev["weeks"] == est["p50Weeks"] and ev["weeksP90"] == est["p90Weeks"] >= est["p50Weeks"]
    assert ev["weeks"] * 2 == int(ev["weeks"] * 2)  # half weeks
    idea = next(i for i in demo.get("/api/ideas").json() if i["id"] == "usage-alerts")
    assert [t["id"] for t in est["tickets"]] == [t["id"] for t in idea["tickets"] if t["area"] != "Idea"]
    assert idea["evaluation"]["weeksP90"] == ev["weeksP90"]
    log = demo.get("/api/events").json()[0]
    assert log["kind"] == "idea.evaluated" and "Effort model" in log["text"]


def test_no_build_tickets_means_no_effort_estimate(demo: TestClient):
    idea = demo.post(
        "/api/ideas", json={"title": "Quantum ledger", "pitch": "New.", "tags": ["quantum"]}
    ).json()
    ev = demo.post(f"/api/ideas/{idea['id']}/evaluate").json()
    assert ev["recommendation"] == "insufficient" and "revenue" not in ev
    assert "weeks" not in ev and "effort" not in ev  # only the Idea ticket so far: nothing to estimate yet


def test_models_endpoint_and_reset_keeps_models(demo: TestClient, trained: dict):
    models = demo.get("/api/models").json()
    assert models[0]["version"] == trained["version"] and models[0]["promoted"] is True
    assert set(models[0]["metrics"]) >= {"p50", "p90", "p90Coverage", "p50MaeDays"}
    assert demo.post("/api/sim/reset").status_code == 204
    assert demo.get("/api/models").json()[0]["version"] == trained["version"]
