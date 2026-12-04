import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert
from sqlalchemy.exc import IntegrityError

from app.seed import SeedRefused, load_seed, seed
from app.tables import ticket_dependencies, tickets


def test_health_reports_version_and_database(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "version": "dev", "commit": "local", "database": "ok"}


def test_radar_returns_exactly_the_seed(client: TestClient):
    # The frontend falls back to seed/demo.json when the API is offline, so the two must match.
    res = client.get("/api/radar")
    assert res.status_code == 200
    assert res.json() == load_seed()


def test_radar_keeps_order(client: TestClient):
    body = client.get("/api/radar").json()
    seed_data = load_seed()
    assert [t["id"] for t in body["tickets"]] == [t["id"] for t in seed_data["tickets"]]
    assert [s["id"] for s in body["sources"]] == [s["id"] for s in seed_data["sources"]]


def test_ticket_detail_has_reads_and_dependencies(client: TestClient):
    res = client.get("/api/tickets/BE-10001")
    assert res.status_code == 200
    ticket = res.json()
    assert ticket["area"] == "Backend"
    assert ticket["after"] == ["DATA-10001"]
    assert ticket["uses"] == [{"source": "accounts", "columns": ["account_id", "name"]}]


def test_ticket_without_dependencies_omits_after(client: TestClient):
    assert "after" not in client.get("/api/tickets/PM-10001").json()


def test_unknown_ticket_is_404(client: TestClient):
    assert client.get("/api/tickets/NOPE-1").status_code == 404


def test_ticket_list_matches_radar(client: TestClient):
    assert client.get("/api/tickets").json() == client.get("/api/radar").json()["tickets"]


def test_seed_refuses_to_overwrite_without_reset(engine: Engine):
    with engine.connect() as conn, pytest.raises(SeedRefused):
        seed(conn, load_seed(), reset=False)


def test_database_rejects_a_ticket_depending_on_itself(engine: Engine):
    with engine.connect() as conn, pytest.raises(IntegrityError):
        conn.execute(
            insert(ticket_dependencies).values(ticket_id="DATA-10001", depends_on_id="DATA-10001", position=9)
        )


def test_database_rejects_an_unknown_area(engine: Engine):
    with engine.connect() as conn, pytest.raises(IntegrityError):
        conn.execute(
            insert(tickets).values(
                id="X-1",
                project_id=1,
                area="Marketing",
                short="x",
                title="x",
                priority="low",
                status="todo",
                acceptance="x",
                suggestion="x",
                sort_order=99,
            )
        )
