"""The watcher end to end: upstream change → scan → alert → approve/hold, via the API and Slack."""

import hashlib
import hmac
import json
import time
from collections.abc import Iterator
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text, update

from app import slack
from app.config import REPO_ROOT, settings
from app.seed import load_seed, seed
from app.tables import sources, tickets

CASES = {
    c["action"]: c["changes"] for c in json.loads((REPO_ROOT / "seed" / "watcher-cases.json").read_text())
}


@pytest.fixture
def demo(engine: Engine, client: TestClient, monkeypatch) -> Iterator[TestClient]:
    """A freshly seeded database with demo writes on; reseeded afterwards for other tests."""
    monkeypatch.setattr(settings, "demo_writes", True)
    monkeypatch.setattr(settings, "slack_webhook_url", "")
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
    yield client
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)


def scan(client: TestClient) -> list[dict]:
    res = client.post("/api/watcher/scan")
    assert res.status_code == 200, res.text
    return res.json()["alerts"]


def comparable(alert: dict) -> dict:
    return {k: alert[k] for k in ("change", "direct", "downstream", "level", "fix")}


def test_no_change_no_alert(demo: TestClient):
    assert scan(demo) == []
    assert demo.get("/api/alerts").json() == []


def test_column_rename_is_found_and_traced(demo: TestClient):
    assert demo.post("/api/sim/upstream/rename-amount").status_code == 200
    found = scan(demo)
    assert len(found) == 1
    alert = found[0]
    assert comparable(alert) == CASES["rename-amount"][0]
    assert alert["status"] == "open" and alert["latencySec"] is not None

    # Stored, and the Upstream tab can link the change to the alert.
    assert [a["id"] for a in demo.get("/api/alerts").json()] == [alert["id"]]
    action = next(a for a in demo.get("/api/sim/upstream").json() if a["id"] == "rename-amount")
    assert action["alertId"] == alert["id"] and action["appliedAt"]

    # The radar sees the new column name, and a second scan doesn't repeat the alert.
    orders = next(s for s in demo.get("/api/radar").json()["sources"] if s["id"] == "orders")
    assert "amount" in orders["columns"] and "amount_usd" not in orders["columns"]
    assert scan(demo) == []


def test_every_upstream_change_matches_the_shared_cases(demo: TestClient):
    # Each shared case starts from the clean seed, so reset between changes.
    for action in CASES:
        assert demo.post("/api/sim/reset").status_code == 204
        assert demo.post(f"/api/sim/upstream/{action}").status_code == 200
        found = scan(demo)
        assert [comparable(a) for a in found] == CASES[action], action
        expected_status = ["logged" if c["level"] == 1 else "open" for c in CASES[action]]
        assert [a["status"] for a in found] == expected_status


def test_approve_updates_the_tickets_and_cannot_repeat(demo: TestClient, engine: Engine):
    demo.post("/api/sim/upstream/rename-amount")
    alert = scan(demo)[0]
    res = demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "approve"})
    assert res.status_code == 200
    assert res.json()["status"] == "approved" and res.json()["resolvedVia"] == "radar"
    with engine.connect() as conn:
        assert (
            conn.execute(select(tickets.c.suggestion).where(tickets.c.id == "DATA-10001")).scalar_one()
            == alert["fix"]
        )
    assert demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "approve"}).status_code == 409
    assert demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "hold"}).status_code == 409


def test_hold_keeps_it_open_for_a_later_approval(demo: TestClient):
    demo.post("/api/sim/upstream/migrate-orders")
    alert = scan(demo)[0]
    assert demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "hold"}).json()["status"] == "held"
    assert demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "hold"}).status_code == 409
    assert demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "approve"}).status_code == 200


def test_logged_alerts_cannot_be_approved(demo: TestClient):
    demo.post("/api/sim/upstream/add-region")
    alert = scan(demo)[0]
    assert alert["status"] == "logged"
    assert demo.post(f"/api/alerts/{alert['id']}/resolve", json={"action": "approve"}).status_code == 409


def test_upstream_change_once_only_and_known_ids_only(demo: TestClient):
    assert demo.post("/api/sim/upstream/drop-feature").status_code == 200
    assert demo.post("/api/sim/upstream/drop-feature").status_code == 409
    assert demo.post("/api/sim/upstream/no-such-change").status_code == 404


def test_reset_clears_alerts_and_changes(demo: TestClient):
    demo.post("/api/sim/upstream/rename-amount")
    scan(demo)
    assert demo.post("/api/sim/reset").status_code == 204
    assert demo.get("/api/alerts").json() == []
    assert all(a.get("appliedAt") is None for a in demo.get("/api/sim/upstream").json())
    assert demo.get("/api/radar").json() == load_seed()


def test_demo_tables_do_not_go_stale_on_their_own(demo: TestClient, engine: Engine):
    # Days pass with no simulated change: the demo's upstream jobs keep tables fresh.
    with engine.begin() as conn:
        conn.execute(update(sources).values(last_updated_at=text("now() - interval '5 days'")))
    assert scan(demo) == []


def test_writes_are_off_unless_enabled(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "demo_writes", False)
    assert client.post("/api/watcher/scan").status_code == 403
    assert client.post("/api/sim/upstream/rename-amount").status_code == 403
    assert client.post("/api/alerts/1/resolve", json={"action": "approve"}).status_code == 403
    assert client.post("/api/sim/reset").status_code == 403
    assert client.get("/api/alerts").status_code == 200  # reads stay public


# ── Slack ───────────────────────────────────────────────────────────────────────


@pytest.fixture
def posts(monkeypatch) -> list[tuple[str, dict]]:
    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(slack, "_post", lambda url, body: sent.append((url, body)))
    return sent


def test_scan_posts_level_3_with_buttons_and_skips_level_1(demo: TestClient, posts, monkeypatch):
    monkeypatch.setattr(settings, "slack_webhook_url", "https://hooks.slack.test/T/B/X")
    demo.post("/api/sim/upstream/add-region")  # level 1: not posted
    demo.post("/api/sim/upstream/rename-amount")  # level 3: posted with buttons
    scan(demo)
    assert len(posts) == 1
    url, body = posts[0]
    assert url == "https://hooks.slack.test/T/B/X"
    buttons = body["blocks"][-1]["elements"]
    assert [b.get("action_id") for b in buttons] == ["alert_approve", "alert_hold", None]


def test_no_webhook_means_no_posts(demo: TestClient, posts):
    demo.post("/api/sim/upstream/rename-amount")
    scan(demo)
    assert posts == []


SECRET = "test-signing-secret"


def slack_click(client: TestClient, alert_id: int, action_id: str, *, secret=SECRET, age=0, user="annie"):
    payload = {
        "type": "block_actions",
        "user": {"username": user},
        "actions": [{"action_id": action_id, "value": str(alert_id)}],
        "response_url": "https://hooks.slack.test/actions/reply",
    }
    body = urlencode({"payload": json.dumps(payload)}).encode()
    ts = str(int(time.time()) - age)
    sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    return client.post(
        "/api/slack/actions",
        content=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Slack-Request-Timestamp": ts,
            "X-Slack-Signature": sig,
        },
    )


def test_slack_approve_click_resolves_and_replaces_the_message(demo: TestClient, posts, monkeypatch):
    monkeypatch.setattr(settings, "slack_signing_secret", SECRET)
    demo.post("/api/sim/upstream/rename-amount")
    alert = scan(demo)[0]
    # Slack clicks are authenticated by Slack's signature, not by the demo switch.
    monkeypatch.setattr(settings, "demo_writes", False)

    assert slack_click(demo, alert["id"], "alert_approve").status_code == 200
    stored = next(a for a in demo.get("/api/alerts").json() if a["id"] == alert["id"])
    assert (
        stored["status"] == "approved"
        and stored["resolvedVia"] == "slack"
        and stored["resolvedBy"] == "annie"
    )
    assert posts and posts[-1][0] == "https://hooks.slack.test/actions/reply"
    assert posts[-1][1]["replace_original"] is True and "Approved by annie" in posts[-1][1]["text"]


def test_slack_rejects_bad_or_old_signatures(demo: TestClient, posts, monkeypatch):
    monkeypatch.setattr(settings, "slack_signing_secret", SECRET)
    demo.post("/api/sim/upstream/rename-amount")
    alert = scan(demo)[0]
    assert slack_click(demo, alert["id"], "alert_approve", secret="wrong").status_code == 401
    assert slack_click(demo, alert["id"], "alert_approve", age=600).status_code == 401
    stored = next(a for a in demo.get("/api/alerts").json() if a["id"] == alert["id"])
    assert stored["status"] == "open"


def test_slack_endpoint_off_without_a_signing_secret(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "slack_signing_secret", "")
    assert client.post("/api/slack/actions", content=b"payload=%7B%7D").status_code == 503
