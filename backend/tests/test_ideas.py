"""Ideas end to end through the API: list, evaluate, confirm, decide, publish; and the activity log."""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, text, update
from sqlalchemy.exc import DBAPIError

from app.config import REPO_ROOT, settings
from app.seed import load_seed, seed
from app.tables import events
from tests.conftest import change, sign_in

SEED_IDEAS = json.loads((REPO_ROOT / "seed" / "ideas.json").read_text())
CASES = json.loads((REPO_ROOT / "seed" / "evaluate-cases.json").read_text())["cases"]


@pytest.fixture
def demo(engine: Engine, client: TestClient, monkeypatch) -> Iterator[TestClient]:
    """Freshly seeded, demo writes on; reseeded afterwards for the other tests."""
    monkeypatch.setattr(settings, "demo_writes", True)
    monkeypatch.setattr(settings, "slack_webhook_url", "")
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
    sign_in(client, "maya")  # Product: may submit and decide ideas
    yield client
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)


def expected(idea: str, confirmed: list[bool], catalog: str = "seed") -> dict:
    return next(
        c for c in CASES if c["idea"] == idea and c["catalog"] == catalog and c["confirmed"] == confirmed
    )["evaluation"]


def kinds(client: TestClient) -> list[str]:
    return [e["kind"] for e in client.get("/api/events").json()]


def test_ideas_are_seeded_with_their_drafts(demo: TestClient):
    got = demo.get("/api/ideas").json()
    assert [i["id"] for i in got] == [i["id"] for i in SEED_IDEAS]
    for idea, seeded in zip(got, SEED_IDEAS, strict=True):
        assert idea["tickets"] == seeded["tickets"]
        assert [{"text": a["text"], "owner": a["owner"]} for a in idea["assumptions"]] == seeded[
            "assumptions"
        ]
        assert all(a["confirmed"] is False for a in idea["assumptions"])
        assert "decision" not in idea and "evaluation" not in idea


def test_evaluation_matches_the_shared_cases_and_is_stored(demo: TestClient):
    ev = demo.post("/api/ideas/usage-alerts/evaluate").json()
    want = expected("usage-alerts", [])
    assert ev["recommendation"] == want["recommendation"] and ev["revenue"] == want["revenue"]
    assert ev["feasibility"] == want["feasibility"] and ev["reason"] == want["reason"]
    assert (
        ev["similar"] == want["similar"] and ev["modelVersion"] == "rules-v2"
    )  # no effort model trained in this database
    stored = next(i for i in demo.get("/api/ideas").json() if i["id"] == "usage-alerts")["evaluation"]
    assert stored["id"] == ev["id"]
    assert kinds(demo)[0] == "idea.evaluated"


def test_confirming_assumptions_changes_the_recommendation(demo: TestClient):
    for pos in (0, 1):
        res = demo.put(f"/api/ideas/usage-alerts/assumptions/{pos}", json={"confirmed": True})
        assert res.status_code == 200
    assert demo.post("/api/ideas/usage-alerts/evaluate").json()["recommendation"] == "go"
    idea = demo.put("/api/ideas/usage-alerts/assumptions/1", json={"confirmed": False}).json()
    assert [a["confirmed"] for a in idea["assumptions"]] == [True, False]
    assert demo.put("/api/ideas/usage-alerts/assumptions/7", json={"confirmed": True}).status_code == 404


def test_go_publishes_the_tickets_and_the_watcher_sees_them(demo: TestClient):
    res = demo.post("/api/ideas/usage-alerts/decision", json={"decision": "go"})
    assert res.status_code == 200
    body = res.json()
    assert body["idea"]["decision"] == "go"
    assert body["published"] == [t["id"] for t in SEED_IDEAS[0]["tickets"]]

    radar = {t["id"]: t for t in demo.get("/api/radar").json()["tickets"]}
    assert radar["PM-10003"]["status"] == "done" and radar["DATA-10002"]["status"] == "todo"
    assert (
        radar["DATA-10002"]["after"] == ["DPLAT-10001"] and radar["DATA-10002"]["project"] == "Usage alerts"
    )

    # Dropping usage_events.feature now breaks the published usage-alert tickets.
    change(demo, "drop-feature")
    alert = demo.post("/api/watcher/scan").json()["alerts"][0]
    assert alert["level"] == 3 and alert["direct"] == ["DPLAT-10001", "DATA-10002"]
    sign_in(demo, "maya")

    # Decided ideas are final.
    assert demo.post("/api/ideas/usage-alerts/decision", json={"decision": "pass"}).status_code == 409
    assert demo.put("/api/ideas/usage-alerts/assumptions/0", json={"confirmed": True}).status_code == 409
    log = kinds(demo)
    assert "idea.go" in log and "tickets.published" in log and "alert.detected" in log


def test_decision_records_what_was_recommended(demo: TestClient, engine: Engine):
    demo.post("/api/ideas/invoice-themes/decision", json={"decision": "validate"})
    demo.post("/api/ideas/invoice-themes/decision", json={"decision": "pass"})  # validate isn't final
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT decision, recommendation FROM decisions ORDER BY id")).all()
    assert [tuple(r) for r in rows] == [("validate", "pass"), ("pass", "pass")]
    texts = [e["text"] for e in demo.get("/api/events").json()]
    assert any("Validate first (recommendation was Pass)" in t for t in texts)


def test_submitting_a_new_idea(demo: TestClient):
    res = demo.post(
        "/api/ideas",
        json={
            "title": "Slack digest for alerts",
            "pitch": "One daily message.",
            "tags": ["Notifications", "slack"],
        },
    )
    assert res.status_code == 201
    idea = res.json()
    assert idea["id"] == "slack-digest-for-alerts" and idea["origin"] == "radar"
    assert idea["tags"] == ["notifications", "slack"]
    assert [t["id"] for t in idea["tickets"]] == ["PM-10005"] and idea["tickets"][0]["area"] == "Idea"
    # Its tags overlap two shipped projects by 0.25, the similarity threshold.
    ev = demo.post(f"/api/ideas/{idea['id']}/evaluate").json()
    assert [s["project"] for s in ev["similar"]] == ["H-01", "H-04"]
    assert ev["revenue"] == {"low": 41_000, "high": 169_000}  # $60k and $150k disagree: a wide range

    unlike = demo.post(
        "/api/ideas", json={"title": "Quantum ledger", "pitch": "New.", "tags": ["quantum"]}
    ).json()
    assert demo.post(f"/api/ideas/{unlike['id']}/evaluate").json()["recommendation"] == "insufficient"

    again = demo.post(
        "/api/ideas", json={"title": "Slack digest for alerts", "pitch": "Again.", "tags": ["x"]}
    ).json()
    assert (
        again["id"] == "slack-digest-for-alerts-2" and again["tickets"][0]["id"] == "PM-10007"
    )  # never reused
    assert (
        demo.post("/api/ideas", json={"title": "No tags", "pitch": "Hmm.", "tags": [" "]}).status_code == 422
    )


def test_activity_log_is_newest_first_and_append_only(demo: TestClient, engine: Engine):
    change(demo, "rename-amount")
    demo.post("/api/watcher/scan")
    log = demo.get("/api/events").json()
    assert [e["kind"] for e in log[:3]] == ["alert.traced", "alert.detected", "upstream.changed"]
    assert log[-1]["kind"] == "demo.loaded"
    with engine.begin() as conn, pytest.raises(DBAPIError, match="append-only"):
        conn.execute(update(events).values(text="rewritten"))
    with engine.begin() as conn, pytest.raises(DBAPIError, match="append-only"):
        conn.execute(delete(events))


def test_alert_actions_are_logged_with_where_they_came_from(demo: TestClient):
    change(demo, "migrate-orders")
    alert = demo.post("/api/watcher/scan").json()["alerts"][0]
    sign_in(demo, "raj")
    demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "hold"})
    held = demo.get("/api/events").json()[0]
    assert held["kind"] == "alert.held" and held["via"] == "radar" and held["subjectId"] == str(alert["id"])
    assert held["person"] == "Raj Patel (Data Pipeline)"


def test_idea_writes_are_off_unless_enabled(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "demo_writes", False)
    assert client.post("/api/ideas", json={"title": "abc", "pitch": "abc", "tags": ["a"]}).status_code == 403
    assert client.post("/api/ideas/usage-alerts/evaluate").status_code == 403
    assert client.put("/api/ideas/usage-alerts/assumptions/0", json={"confirmed": True}).status_code == 403
    assert client.post("/api/ideas/usage-alerts/decision", json={"decision": "go"}).status_code == 403
    assert client.get("/api/ideas").status_code == 200 and client.get("/api/events").status_code == 200


def test_keys_follow_each_teams_highest_number_and_skip_other_formats():
    from app.ticket_keys import highest

    assert highest(["BE-10003", "BE-10012", "FE-10001", "P-042-3", "NOPE-1", "be-99999"]) == {
        "BE": 10012,
        "FE": 10001,
    }
