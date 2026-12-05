"""Pushing changes to open pages over API Gateway WebSockets (app/live.py)."""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

import index
from app import access, db, live
from app.config import settings
from app.seed import load_seed, seed
from app.tables import live_connections
from tests.conftest import changed


class Gone(Exception):
    response = {"Error": {"Code": "GoneException"}}


class FakeGateway:
    """Records what would be posted; some connections have gone away."""

    def __init__(self, gone: set[str] = frozenset()):
        self.posted: list[tuple[str, dict]] = []
        self.gone = gone

    def post_to_connection(self, ConnectionId, Data):  # noqa: N803 (boto3's argument names)
        if ConnectionId in self.gone:
            raise Gone()
        self.posted.append((ConnectionId, json.loads(Data)))


def ws_event(kind: str, connection_id: str, cookie: str | None = "signed-in") -> dict:
    headers = {}
    if cookie == "signed-in":
        headers["Cookie"] = f"{access.COOKIE}={access.sign('lena')}"
    elif cookie:
        headers["Cookie"] = cookie
    return {
        "requestContext": {"eventType": kind, "connectionId": connection_id, "routeKey": "$" + kind.lower()},
        "headers": headers,
    }


@pytest.fixture
def lambda_db(engine: Engine, database_url: str, monkeypatch) -> Iterator[Engine]:
    monkeypatch.setattr(settings, "database_url", database_url)
    db.get_engine.cache_clear()
    with engine.begin() as conn:
        conn.execute(live_connections.delete())
    yield engine
    with engine.begin() as conn:
        conn.execute(live_connections.delete())
    db.get_engine.cache_clear()


def ids(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        return {r[0] for r in conn.execute(select(live_connections.c.id))}


def test_pages_connect_and_disconnect_through_the_lambda(lambda_db: Engine):
    assert index.handler(ws_event("CONNECT", "abc="), None) == {"statusCode": 200}
    assert index.handler(ws_event("CONNECT", "def="), None) == {"statusCode": 200}
    assert ids(lambda_db) == {"abc=", "def="}
    assert index.handler(ws_event("MESSAGE", "abc="), None) == {"statusCode": 200}  # ignored
    index.handler(ws_event("DISCONNECT", "abc="), None)
    assert ids(lambda_db) == {"def="}


def test_only_signed_in_pages_can_connect(lambda_db: Engine):
    assert index.handler(ws_event("CONNECT", "anon", cookie=None), None) == {"statusCode": 401}
    assert index.handler(ws_event("CONNECT", "fake", cookie=f"{access.COOKIE}=lena|0||1|1.bad"), None) == {
        "statusCode": 401
    }
    assert ids(lambda_db) == set()


def test_broadcast_tells_every_page_and_forgets_gone_ones(lambda_db: Engine):
    for c in ("a", "b", "c"):
        index.handler(ws_event("CONNECT", c), None)
    gateway = FakeGateway(gone={"b"})
    with lambda_db.begin() as conn:
        assert live.broadcast(conn, ["log", "alerts", "log"], client=gateway) == 2
    assert sorted(c for c, _ in gateway.posted) == ["a", "c"]
    assert gateway.posted[0][1] == {"type": "changed", "what": ["alerts", "log"]}
    assert ids(lambda_db) == {"a", "c"}


def test_nothing_is_pushed_without_an_endpoint(lambda_db: Engine, monkeypatch):
    monkeypatch.setattr(settings, "live_endpoint", "")
    index.handler(ws_event("CONNECT", "a"), None)
    with lambda_db.begin() as conn:
        assert live.broadcast(conn, ["alerts"]) == 0


def test_a_change_is_scanned_at_once_and_pushed(lambda_db: Engine, client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "demo_writes", True)
    monkeypatch.setattr(settings, "slack_webhook_url", "")
    monkeypatch.setattr(settings, "live_endpoint", "https://example.execute-api.test/live")
    gateway = FakeGateway()
    monkeypatch.setattr(live, "_management_client", lambda: gateway)
    with lambda_db.begin() as conn:
        seed(conn, load_seed(), reset=True)
    index.handler(ws_event("CONNECT", "page"), None)
    try:
        found = changed(client, "rename-amount")  # no scan call: the change itself triggered it
        assert [a["level"] for a in found] == [3]
        pushed = [set(m["what"]) for _, m in gateway.posted]
        assert {"alerts", "log", "sources"} in pushed and {"sim", "sources", "log"} in pushed
    finally:
        with lambda_db.begin() as conn:
            seed(conn, load_seed(), reset=True)
