"""The activity log: keyword, time range and actor filters, and paging."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert, text

from app.seed import load_seed, seed
from app.tables import events

T0 = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def logged(engine: Engine, client: TestClient) -> Iterator[TestClient]:
    """A known log: 120 scans an hour apart, plus a few entries worth searching for."""
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
        conn.execute(text("TRUNCATE events RESTART IDENTITY"))
        conn.execute(
            insert(events),
            [
                {
                    "at": T0 + timedelta(hours=i),
                    "actor": "system",
                    "kind": "watcher.scan",
                    "text": f"Scan {i}: no changes.",
                }
                for i in range(120)
            ],
        )
        conn.execute(
            insert(events),
            [
                {"at": T0 + timedelta(hours=10, minutes=1), "actor": "upstream", "kind": "upstream.changed",
                 "text": "Dropped column feature from usage_events."},
                {"at": T0 + timedelta(hours=10, minutes=2), "actor": "you", "via": "slack", "kind": "alert.approved",
                 "text": "Approved the fix for DATA-10002 (usage_events)."},
                {"at": T0 + timedelta(hours=50), "actor": "agent", "kind": "idea.evaluated",
                 "text": "Compared “Slack digest” with 10 past projects. 100% sure_thing."},
            ],
        )  # fmt: skip
    yield client
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)


def get(client: TestClient, **params) -> list[dict]:
    res = client.get("/api/events", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def test_a_page_is_50_newest_first(logged: TestClient):
    page = get(logged)
    assert len(page) == 50
    ids = [e["id"] for e in page]
    assert ids == sorted(ids, reverse=True) and ids[0] == 123


def test_paging_back_with_before_reaches_the_end_without_overlap(logged: TestClient):
    seen, before = [], None
    while True:
        page = get(logged, limit=40, **({"before": before} if before else {}))
        if not page:
            break
        seen += [e["id"] for e in page]
        before = page[-1]["id"]
    assert seen == list(range(123, 0, -1))  # every entry once, newest first


def test_after_fetches_only_what_is_new(logged: TestClient):
    assert [e["id"] for e in get(logged, after=120)] == [123, 122, 121]


def test_keyword_matches_text_or_kind_case_insensitively(logged: TestClient):
    assert {e["kind"] for e in get(logged, q="USAGE_EVENTS")} == {"upstream.changed", "alert.approved"}
    assert [e["kind"] for e in get(logged, q="approved")] == ["alert.approved"]  # kind matches too
    # Every word must appear.
    assert [e["kind"] for e in get(logged, q="usage_events dropped")] == ["upstream.changed"]


def test_wildcards_in_the_keyword_are_literal(logged: TestClient):
    assert get(logged, q="100%") and get(logged, q="sure_thing")
    assert get(logged, q="%") == get(logged, q="100%")  # "%" alone matches only text containing a %
    assert get(logged, q="sure_xhing") == []


def test_time_range_and_actor(logged: TestClient):
    window = get(
        logged, since=(T0 + timedelta(hours=10)).isoformat(), until=(T0 + timedelta(hours=11)).isoformat()
    )
    assert [e["kind"] for e in window] == ["alert.approved", "upstream.changed", "watcher.scan"]
    assert [e["text"] for e in get(logged, actor="you")] == [
        "Approved the fix for DATA-10002 (usage_events)."
    ]
    combined = get(logged, q="scan", since=(T0 + timedelta(hours=100)).isoformat(), limit=200)
    assert len(combined) == 20 and all(e["kind"] == "watcher.scan" for e in combined)


def test_bad_filters_are_rejected(logged: TestClient):
    assert logged.get("/api/events", params={"limit": 0}).status_code == 422
    assert logged.get("/api/events", params={"limit": 1000}).status_code == 422
    assert logged.get("/api/events", params={"actor": "robot"}).status_code == 422
    assert logged.get("/api/events", params={"since": "yesterday"}).status_code == 422
