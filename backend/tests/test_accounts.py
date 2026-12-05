"""Password sign-in, lockout, password changes, sessions, and the admin acting as people."""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, update

from app import access
from app.config import REPO_ROOT, settings
from app.passwords import check_password, hash_password, new_password
from app.tables import accounts
from tests.conftest import TEST_HASH, TEST_PASSWORD, sign_in


@pytest.fixture
def demo(engine: Engine, client: TestClient, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "demo_writes", True)
    client.cookies.clear()
    yield client
    client.cookies.clear()
    with engine.begin() as conn:  # undo lockouts and password changes for the other tests
        conn.execute(update(accounts).values(password_hash=TEST_HASH, failed_attempts=0, locked_until=None))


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


def test_changing_your_password(demo: TestClient):
    sign_in(demo, "kenji")
    url = "/api/account/password"
    assert demo.post(url, json={"current": "wrong", "new": "a-new-password"}).status_code == 403
    assert demo.post(url, json={"current": TEST_PASSWORD, "new": "short"}).status_code == 422
    assert demo.post(url, json={"current": TEST_PASSWORD, "new": "a-new-password"}).status_code == 204
    demo.delete("/api/session")
    assert demo.post("/api/session", json={"username": "kenji", "password": TEST_PASSWORD}).status_code == 401
    sign_in(demo, "kenji", "a-new-password")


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
