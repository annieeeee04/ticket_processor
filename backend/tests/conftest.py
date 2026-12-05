"""Tests run against a real Postgres.

CI sets TEST_DATABASE_URL to a Postgres service container. Locally, without it, the
tests start a throwaway Postgres from the pgserver package (no install needed).
"""

import json
import os
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, update

from app.config import BACKEND_DIR, REPO_ROOT
from app.db import make_engine
from app.main import app, engine_dep
from app.passwords import hash_password
from app.seed import load_seed, seed
from app.tables import accounts


@pytest.fixture(scope="session")
def database_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        yield url
        return
    pgserver = pytest.importorskip("pgserver")
    server = pgserver.get_server(tmp_path_factory.mktemp("pgdata"), cleanup_mode="stop")
    yield server.get_uri()


def alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    cfg = alembic_config(database_url)
    # Down then up proves the migration reverses cleanly, and starts from an empty schema.
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = make_engine(database_url)
    with eng.begin() as conn:
        seed(conn, load_seed(), reset=True)
        # Tests sign in with one known password (the demo's real ones are in demo-accounts.local.md).
        conn.execute(update(accounts).values(password_hash=TEST_HASH))
    yield eng
    eng.dispose()


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    app.dependency_overrides[engine_dep] = lambda: engine
    with TestClient(app) as c:
        sign_in(c, "admin")  # reading needs a session; tests sign in as someone else to act
        yield c
    app.dependency_overrides.clear()


# ── Signing in (app/access.py) ──────────────────────────────────────────────────

_UPSTREAM = {a["id"]: a for a in json.loads((REPO_ROOT / "seed" / "upstream.json").read_text())}
# One fictional person per owning team (seed/people.json).
OWNER_PERSON = {
    "Data Platform team": "lena",
    "Accounts team": "sam",
    "Billing team": "nora",
    "Backend team": "sofia",
    "DevOps team": "tom",
}


TEST_PASSWORD = "test-password-123"
TEST_HASH = hash_password(TEST_PASSWORD, n=2**10)  # cheap to check: tests sign in a lot


def sign_in(client: TestClient, username: str, password: str = TEST_PASSWORD) -> None:
    """Sign in with a username and password. Usernames are the people's ids (lena, raj, ...)."""
    res = client.post("/api/session", json={"username": username, "password": password})
    assert res.status_code == 200, res.text


def change(client: TestClient, action_id: str):
    """Make a simulated change as someone on the team that owns the table."""
    action = _UPSTREAM.get(action_id)
    sign_in(client, OWNER_PERSON[action["team"]] if action else "lena")
    return client.post(f"/api/sim/upstream/{action_id}")


def changed(client: TestClient, action_id: str) -> list[dict]:
    """Make the change as its owner and return the alerts it raised. The API scans right after
    a change (event-driven), so there is no separate scan to wait for."""
    action = _UPSTREAM.get(action_id)
    sign_in(client, OWNER_PERSON[action["team"]] if action else "lena")
    before = max((a["id"] for a in client.get("/api/alerts").json()), default=0)
    res = change(client, action_id)
    assert res.status_code == 200, res.text
    return [a for a in client.get("/api/alerts").json() if a["id"] > before][::-1]
