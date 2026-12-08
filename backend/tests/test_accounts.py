"""Password sign-in, lockout, password changes, sessions, and the admin acting as people."""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, update

from app import access
from app.config import REPO_ROOT, settings
from app.passwords import check_password, hash_password, new_password
from app.tables import account_requests, accounts
from tests.conftest import TEST_HASH, TEST_PASSWORD, sign_in


@pytest.fixture
def demo(engine: Engine, client: TestClient, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "demo_writes", True)
    client.cookies.clear()
    yield client
    client.cookies.clear()
    with engine.begin() as conn:  # undo lockouts, password and username changes for the other tests
        conn.execute(delete(account_requests))
        conn.execute(
            update(accounts).values(
                username=accounts.c.id, password_hash=TEST_HASH, failed_attempts=0, locked_until=None
            )
        )


def session(client: TestClient) -> dict:
    return client.get("/api/people").json()["session"]


def test_passwords_hash_and_check():
    pw = new_password()
    assert len(pw) == 14 and pw.count("-") == 2
    stored = hash_password(pw, n=2**10)
    assert stored.startswith("scrypt$1024$") and pw not in stored
    assert check_password(pw, stored) and not check_password(pw + "x", stored)
    assert not check_password(pw, "md5$whatever")


def test_seed_holds_only_hashes_and_everyone_has_an_account():
    data = json.loads((REPO_ROOT / "seed" / "accounts.json").read_text())["accounts"]
    assert {a["id"] for a in data} == set(access.PEOPLE) | {"admin"}
    assert all(a["passwordHash"].startswith("scrypt$") for a in data)
    assert [a["id"] for a in data if a["admin"]] == ["admin"]
    assert access.PEOPLE["annie"].label == "Annie Zhang (Backend)"


def test_sign_in_with_a_password(demo: TestClient):
    assert session(demo) == {"isAdmin": False}
    assert demo.post("/api/session", json={"username": "lena", "password": "wrong"}).status_code == 401
    assert demo.post("/api/session", json={"username": "nobody", "password": TEST_PASSWORD}).json() == {
        "detail": "Wrong username or password."
    }  # same answer: the username's existence isn't revealed
    sign_in(demo, "LENA ")  # usernames ignore case and spaces
    assert session(demo) == {
        "account": "lena",
        "isAdmin": False,
        "me": {
            "id": "lena",
            "name": "Lena Park",
            "team": "DPLAT",
            "teamName": "Data Platform",
            "role": "Data platform engineer",
        },
    }
    demo.delete("/api/session")
    assert session(demo) == {"isAdmin": False}


def test_five_wrong_passwords_lock_the_account(demo: TestClient):
    for _ in range(5):
        assert demo.post("/api/session", json={"username": "raj", "password": "nope"}).status_code == 401
    res = demo.post("/api/session", json={"username": "raj", "password": TEST_PASSWORD})
    assert res.status_code == 429 and "Try again in 15 minutes" in res.json()["detail"]
    sign_in(demo, "lena")  # other accounts are not affected
    assert demo.get("/api/events").json()[0]["kind"] == "account.locked"


def test_an_employee_cannot_act_as_anyone_else(demo: TestClient):
    sign_in(demo, "lena")
    assert demo.post("/api/admin/act-as", json={"personId": "maya"}).status_code == 403
    assert demo.get("/api/admin/people").status_code == 403
    assert demo.post("/api/ideas/usage-alerts/decision", json={"decision": "go"}).status_code == 403


def test_the_admin_acts_as_people_and_the_log_says_so(demo: TestClient):
    sign_in(demo, "admin")
    assert session(demo) == {"account": "admin", "isAdmin": True}
    res = demo.post("/api/ideas/usage-alerts/decision", json={"decision": "validate"})
    assert res.status_code == 403 and "pick someone to act as" in res.json()["detail"]
    acting = demo.post("/api/admin/act-as", json={"personId": "maya"}).json()
    assert acting["me"]["name"] == "Maya Chen" and acting["isAdmin"] is True
    assert demo.post("/api/ideas/usage-alerts/decision", json={"decision": "validate"}).status_code == 200
    log = demo.get("/api/events").json()
    assert next(e for e in log if e["kind"] == "idea.validate")["person"] == "Maya Chen (Product) · by admin"
    assert any(e["kind"] == "admin.act_as" for e in log)
    assert demo.post("/api/admin/act-as", json={"personId": None}).json() == {
        "account": "admin",
        "isAdmin": True,
    }
    assert demo.post("/api/admin/act-as", json={"personId": "ghost"}).status_code == 404


def test_the_admin_searches_and_filters_people(demo: TestClient):
    sign_in(demo, "admin")
    everyone = demo.get("/api/admin/people").json()
    assert everyone["total"] == len(access.PEOPLE)
    assert [p["id"] for p in demo.get("/api/admin/people", params={"team": "BE"}).json()["people"]] == [
        "annie",
        "sofia",
    ]
    found = demo.get("/api/admin/people", params={"q": "pipeline raj"}).json()["people"]
    assert [p["name"] for p in found] == ["Raj Patel"]
    # Every word must match: "data engineer" finds the data platform, data and database engineers.
    assert len(demo.get("/api/admin/people", params={"q": "data engineer"}).json()["people"]) == 3
    page = demo.get("/api/admin/people", params={"limit": 5, "offset": 10}).json()
    assert page["total"] == len(access.PEOPLE) and len(page["people"]) == len(access.PEOPLE) - 10


def ask(client: TestClient, kind: str, current: str = TEST_PASSWORD, **new):
    return client.post("/api/account/requests", json={"kind": kind, "current": current, **new})


def test_a_password_change_waits_for_the_admin(demo: TestClient):
    sign_in(demo, "kenji")
    assert ask(demo, "password", "wrong", password="a-new-password").status_code == 403
    assert ask(demo, "password", password="short").status_code == 422
    req = ask(demo, "password", password="a-new-password").json()
    assert req["status"] == "pending" and "passwordHash" not in req
    assert ask(demo, "password", password="another-password").status_code == 409  # one at a time
    settings_ = demo.get("/api/account/settings").json()
    assert settings_["needsApproval"] is True
    assert {lim["kind"]: lim["used"] for lim in settings_["limits"]} == {"password": 1, "username": 0}
    # Nothing changes until the admin approves.
    demo.delete("/api/session")
    assert (
        demo.post("/api/session", json={"username": "kenji", "password": "a-new-password"}).status_code == 401
    )
    assert demo.post(f"/api/admin/account-requests/{req['id']}", json={"approve": True}).status_code == 401
    sign_in(demo, "kenji")
    assert demo.get("/api/admin/account-requests").status_code == 403  # employees can't approve
    demo.delete("/api/session")
    sign_in(demo, "admin")
    queue = demo.get("/api/admin/account-requests").json()
    assert [(r["account"], r["kind"]) for r in queue] == [("kenji", "password")]
    assert demo.get("/api/account/settings").json()["pendingForAdmin"] == 1
    done = demo.post(f"/api/admin/account-requests/{req['id']}", json={"approve": True}).json()
    assert done["status"] == "approved"
    assert demo.post(f"/api/admin/account-requests/{req['id']}", json={"approve": True}).status_code == 404
    demo.delete("/api/session")
    assert demo.post("/api/session", json={"username": "kenji", "password": TEST_PASSWORD}).status_code == 401
    sign_in(demo, "kenji", "a-new-password")


def test_a_username_change_signs_in_with_the_new_name(demo: TestClient):
    sign_in(demo, "raj")
    assert ask(demo, "username", username="Lena").status_code == 409  # taken (case doesn't matter)
    assert ask(demo, "username", username="r").status_code == 422
    assert ask(demo, "username", username="raj").status_code == 422  # already yours
    req = ask(demo, "username", username="raj.patel").json()
    assert (req["newUsername"], req["status"]) == ("raj.patel", "pending")
    demo.delete("/api/session")
    sign_in(demo, "admin")
    rejected = demo.post(
        f"/api/admin/account-requests/{req['id']}", json={"approve": False, "note": "Keep it short"}
    ).json()
    assert (rejected["status"], rejected["note"]) == ("rejected", "Keep it short")
    demo.delete("/api/session")
    sign_in(demo, "raj")
    mine = demo.get("/api/account/settings").json()
    assert mine["requests"][0]["status"] == "rejected"
    assert mine["limits"][1] == {
        "kind": "username",
        "max": 3,
        "window": "30 days",
        "used": 0,
    }  # rejected: free
    req = ask(demo, "username", username="raj.patel").json()
    demo.delete("/api/session")
    sign_in(demo, "admin")
    demo.post(f"/api/admin/account-requests/{req['id']}", json={"approve": True})
    demo.delete("/api/session")
    assert demo.post("/api/session", json={"username": "raj", "password": TEST_PASSWORD}).status_code == 401
    sign_in(demo, "raj.patel")
    assert session(demo)["account"] == "raj.patel" and session(demo)["me"]["id"] == "raj"
    log = demo.get("/api/events").json()
    assert any(e["kind"] == "account.approved" and "raj.patel" in e["text"] for e in log)


def test_changes_are_limited(demo: TestClient, engine: Engine):
    sign_in(demo, "maya")
    for n in range(3):
        req = ask(demo, "password", password=f"new-password-{n}").json()
        with engine.begin() as conn:  # the admin approves each one
            conn.execute(
                update(account_requests).where(account_requests.c.id == req["id"]).values(status="approved")
            )
    res = ask(demo, "password", password="new-password-4")
    assert res.status_code == 429 and "3 times in 30 minutes" in res.json()["detail"]
    limit = demo.get("/api/account/settings").json()["limits"][0]
    assert limit["used"] == 3 and limit["nextAt"]
    # A cancelled request doesn't count.
    with engine.begin() as conn:
        conn.execute(delete(account_requests))
    req = ask(demo, "username", username="maya.chen").json()
    assert demo.post(f"/api/account/requests/{req['id']}/cancel").status_code == 204
    assert demo.post(f"/api/account/requests/{req['id']}/cancel").status_code == 404
    assert demo.get("/api/account/settings").json()["limits"][1]["used"] == 0


def test_the_admin_changes_their_own_at_once(demo: TestClient):
    sign_in(demo, "admin")
    assert ask(demo, "password", password="admin-new-password").json()["status"] == "approved"
    demo.delete("/api/session")
    sign_in(demo, "admin", "admin-new-password")
    assert demo.get("/api/account/settings").json()["needsApproval"] is False


def test_sessions_end_when_idle_or_old_and_cannot_be_forged():
    t0 = 1_000_000
    cookie = access.sign("lena", now=t0)
    assert access.verify(cookie, now=t0 + 25 * 60).person.id == "lena"
    assert access.verify(cookie, now=t0 + 31 * 60) is None  # 30 minutes without activity
    kept = access.refreshed(cookie, now=t0 + 25 * 60)  # the page's keepalive while you work
    assert access.verify(kept, now=t0 + 50 * 60).person.id == "lena"
    assert access.refreshed(cookie, now=t0 + 31 * 60) is None  # too late to keep alive
    # However active, a session ends 12 hours after signing in.
    for minutes in range(20, 12 * 60, 20):
        kept = access.refreshed(kept, now=t0 + minutes * 60) or kept
    assert access.verify(kept, now=t0 + 12 * 3600 + 60) is None
    payload, mac = cookie.rsplit(".", 1)
    assert access.verify(payload.replace("lena|0", "admin|1") + "." + mac) is None


def test_keepalive_extends_the_session_and_reports_when_it_ended(demo: TestClient):
    sign_in(demo, "maya")
    assert demo.post("/api/session/keepalive").status_code == 204
    assert demo.get("/api/people").json()["idleMinutes"] == 30
    demo.cookies.clear()
    demo.cookies.set(access.COOKIE, access.sign("maya", now=1_000_000))  # long idle
    assert demo.post("/api/session/keepalive").status_code == 401
    assert demo.get("/api/radar").status_code == 401
