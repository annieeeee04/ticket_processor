"""Signing in, what each team may do, and the owner ↔ affected-team requests on alerts."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from app import access
from app.config import settings
from app.seed import load_seed, seed
from app.tables import tickets
from tests.conftest import change, changed, sign_in


@pytest.fixture
def demo(engine: Engine, client: TestClient, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "demo_writes", True)
    monkeypatch.setattr(settings, "slack_webhook_url", "")
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
    client.cookies.clear()
    yield client
    client.cookies.clear()
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)


def renamed_amount(client: TestClient) -> dict:
    """public.orders.amount_usd renamed: DATA-10001 reads it; BE, FE, OPS and QA tickets come after."""
    return changed(client, "rename-amount")[0]


# ── Signing in ──────────────────────────────────────────────────────────────────


def test_sign_in_and_out(demo: TestClient):
    assert demo.get("/api/people").json().get("me") is None
    sign_in(demo, "lena")
    me = demo.get("/api/people").json()["me"]
    assert me == {
        "id": "lena",
        "name": "Lena Park",
        "team": "DPLAT",
        "teamName": "Data Platform",
        "role": "Data platform engineer",
    }
    assert demo.delete("/api/session").status_code == 204
    assert demo.get("/api/people").json().get("me") is None
    assert demo.post("/api/session", json={"username": "nobody", "password": "x"}).status_code == 401


def test_a_forged_cookie_is_ignored(demo: TestClient):
    demo.cookies.set(access.COOKIE, "maya.0000000000000000")
    assert demo.get("/api/people").json().get("me") is None
    assert demo.post("/api/ideas/usage-alerts/decision", json={"decision": "go"}).status_code == 401


def test_every_write_needs_someone_signed_in(demo: TestClient):
    assert demo.post("/api/sim/upstream/rename-amount").status_code == 401
    assert demo.post("/api/ideas/usage-alerts/decision", json={"decision": "go"}).status_code == 401
    assert demo.post("/api/alerts/1/resolve", json={"action": "approve"}).status_code == 401
    # Reading needs a session too (it's an internal tool); only health and sign-in stay open.
    assert demo.get("/api/radar").status_code == 401 and demo.get("/api/alerts").status_code == 401
    assert (
        demo.post("/api/watcher/scan").status_code == 401 and demo.post("/api/sim/reset").status_code == 401
    )
    assert demo.get("/api/health").status_code == 200 and demo.get("/api/people").status_code == 200


# ── What each team may do ───────────────────────────────────────────────────────


def test_only_product_decides_ideas(demo: TestClient):
    sign_in(demo, "lena")
    res = demo.post("/api/ideas/usage-alerts/decision", json={"decision": "go"})
    assert res.status_code == 403 and "Only the Product team" in res.json()["detail"]
    assert (
        demo.post(
            "/api/ideas", json={"title": "Slack digest", "pitch": "One a day.", "tags": ["slack"]}
        ).status_code
        == 403
    )
    assert demo.put("/api/ideas/usage-alerts/assumptions/0", json={"confirmed": True}).status_code == 403
    sign_in(demo, "omar")  # a TPM is on Product too
    assert demo.post("/api/ideas/usage-alerts/decision", json={"decision": "validate"}).status_code == 200
    log = demo.get("/api/events").json()
    assert next(e for e in log if e["kind"] == "idea.validate")["person"] == "Omar Haddad (Product)"


def test_only_the_owner_changes_a_table(demo: TestClient):
    sign_in(demo, "maya")
    res = demo.post("/api/sim/upstream/rename-amount")
    assert res.status_code == 403 and "Data Platform team" in res.json()["detail"]
    sign_in(demo, "tom")  # DevOps owns the staging deploy hook, not orders
    assert demo.post("/api/sim/upstream/rename-amount").status_code == 403
    assert change(demo, "move-deploy-hook").status_code == 200  # as Tom


def test_only_affected_teams_approve_a_fix(demo: TestClient):
    alert = renamed_amount(demo)
    sign_in(demo, "sam")  # Accounts: none of its tickets read orders
    res = demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "approve"})
    assert res.status_code == 403 and "Data Pipeline" in res.json()["detail"]
    sign_in(demo, "kenji")  # Frontend: FE-10001 comes after DATA-10001
    res = demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "hold"})
    assert res.status_code == 200 and res.json()["resolvedBy"] == "Kenji Sato (Frontend)"


# ── Asking the owner, proposing a fix ───────────────────────────────────────────


def test_question_then_answer(demo: TestClient):
    alert = renamed_amount(demo)
    url = f"/api/alerts/{alert['id']}/requests"
    sign_in(demo, "lena")  # the owner doesn't ask itself
    assert demo.post(url, json={"kind": "question", "text": "?"}).status_code == 403
    sign_in(demo, "sam")  # anyone else may ask, affected or not
    asked = demo.post(url, json={"kind": "question", "text": "Is amount in USD too?"}).json()
    assert asked["requests"] == [
        {
            "id": 1,
            "kind": "question",
            "text": "Is amount in USD too?",
            "by": "Sam Okafor (Accounts)",
            "team": "ACCT",
            "at": asked["requests"][0]["at"],
            "status": "open",
        }
    ]
    assert demo.post(f"{url}/1/reply", json={"decision": "answer", "text": "Yes"}).status_code == 403
    sign_in(demo, "lena")
    assert (
        demo.post(f"{url}/1/reply", json={"decision": "approve"}).status_code == 422
    )  # a question is answered
    assert demo.post(f"{url}/1/reply", json={"decision": "answer", "text": " "}).status_code == 422
    done = demo.post(f"{url}/1/reply", json={"decision": "answer", "text": "Yes, same currency."}).json()
    assert done["requests"][0]["status"] == "answered"
    assert done["requests"][0]["reply"]["by"] == "Lena Park (Data Platform)"
    assert done["status"] == "open"  # answering doesn't resolve the alert
    assert demo.post(f"{url}/1/reply", json={"decision": "answer", "text": "Again"}).status_code == 409


def test_proposal_approved_by_the_owner_becomes_the_fix(demo: TestClient, engine: Engine):
    alert = renamed_amount(demo)
    url = f"/api/alerts/{alert['id']}/requests"
    proposal = {"kind": "proposal", "text": "Read amount and keep amount_usd as a view for 30 days."}
    sign_in(demo, "sam")  # not affected: may ask, may not propose
    assert demo.post(url, json=proposal).status_code == 403
    sign_in(demo, "raj")
    assert demo.post(url, json=proposal).json()["requests"][0]["status"] == "open"
    sign_in(demo, "lena")
    approved = demo.post(f"{url}/1/reply", json={"decision": "approve", "text": "OK, view added."}).json()
    assert approved["status"] == "approved" and approved["fix"] == proposal["text"]
    assert approved["resolvedBy"] == "Lena Park (Data Platform)"
    with engine.connect() as conn:
        suggestion = conn.execute(
            select(tickets.c.suggestion).where(tickets.c.id == "DATA-10001")
        ).scalar_one()
    assert suggestion == proposal["text"]
    sign_in(demo, "raj")
    assert demo.post(url, json=proposal).status_code == 409  # approved: nothing more to propose
    kinds = [e["kind"] for e in demo.get("/api/events").json()[:3]]
    assert kinds == ["suggestions.updated", "request.approved", "alert.proposal"]


def test_rejected_proposal_leaves_the_alert_open(demo: TestClient):
    alert = renamed_amount(demo)
    url = f"/api/alerts/{alert['id']}/requests"
    sign_in(demo, "sofia")  # Backend: BE-10001 comes after DATA-10001
    demo.post(url, json={"kind": "proposal", "text": "Keep the old name."})
    sign_in(demo, "lena")
    res = demo.post(f"{url}/1/reply", json={"decision": "reject", "text": "The rename is final."}).json()
    assert res["requests"][0]["status"] == "rejected" and res["status"] == "open"
    assert demo.post(f"{url}/9/reply", json={"decision": "reject"}).status_code == 404
