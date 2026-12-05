"""The agent's change runs: planned from a playbook, shown first, then done all at once or step by step."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from app import runs
from app.config import settings
from app.seed import load_seed, seed
from app.tables import ticket_reads, tickets
from tests.conftest import changed, sign_in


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


def start(client: TestClient, action: str, who: str = "raj") -> dict:
    alert = changed(client, action)[0]
    sign_in(client, who)
    res = client.post(f"/api/alerts/{alert['id']}/runs")
    assert res.status_code == 200, res.text
    return res.json()["runs"][-1]


def step(client: TestClient, run: dict, action: str, n: int | None = None):
    return client.post(f"/api/runs/{run['id']}/steps", json={"action": action, "step": n})


def reads(engine: Engine, ticket: str) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                select(ticket_reads.c.column_name).where(ticket_reads.c.ticket_id == ticket)
            ).scalars()
        )


def test_every_playbook_uses_known_platforms_and_fills_their_forms():
    for kind, steps in runs.PLAYBOOKS.items():
        for s in steps:
            if s["kind"] == "platform":
                components = {c["id"] for c in runs.PLATFORMS[s["platform"]]["components"]}
                assert set(s["fill"]) <= components, (kind, s["platform"])
            assert s["kind"] in ("radar", "platform", "notify")


def test_the_plan_is_shown_first_and_changes_nothing(demo: TestClient, engine: Engine):
    run = start(demo, "rename-amount")
    assert run["status"] == "planned" and run["createdBy"] == "Raj Patel (Data Pipeline)"
    assert [s["kind"] for s in run["steps"]] == ["radar", "radar", "platform", "notify"]
    assert run["steps"][0]["title"] == "Switch DATA-10001 from amount_usd to amount"
    form = {f["label"]: f["value"] for f in run["steps"][2]["fields"]}
    assert (
        form["Table"] == "public.orders"
        and form["Columns"] == "amount"
        and form["Approver team"] == "Data Platform team"
    )
    assert all(s["status"] == "pending" for s in run["steps"])
    assert "amount_usd" in reads(engine, "DATA-10001")  # nothing done yet
    assert demo.post("/api/alerts/1/runs").status_code in (404, 409)  # one open run per alert


def test_step_by_step_with_a_skip(demo: TestClient, engine: Engine):
    run = start(demo, "rename-amount")
    assert step(demo, run, "run", 2).status_code == 409  # step 1 comes first
    one = step(demo, run, "run", 1).json()["runs"][-1]
    assert one["status"] == "running" and one["steps"][0]["status"] == "done"
    assert "amount" in reads(engine, "DATA-10001") and "amount_usd" not in reads(engine, "DATA-10001")
    step(demo, run, "skip", 2)
    three = step(demo, run, "run", 3).json()["runs"][-1]["steps"][2]
    assert three["result"]["evidence"]["platform"] == "Data Access Portal"
    assert three["result"]["evidence"]["requestId"].startswith("DAP-")
    final = step(demo, run, "run", 4).json()["runs"][-1]
    assert final["status"] == "done" and [s["status"] for s in final["steps"]] == [
        "done",
        "skipped",
        "done",
        "done",
    ]
    assert step(demo, run, "run", 4).status_code == 409
    alert = demo.get("/api/alerts").json()[0]
    assert alert["status"] == "approved" and alert["resolvedBy"] == "Raj Patel (Data Pipeline) (agent run)"
    log = [e["kind"] for e in demo.get("/api/events").json()[:2]]
    assert log == ["run.done", "run.step"]


def test_all_at_once(demo: TestClient, engine: Engine):
    run = start(demo, "migrate-orders", who="sofia")  # Backend: BE-10002 reads orders
    done = step(demo, run, "all").json()["runs"][-1]
    assert done["status"] == "done" and all(s["status"] == "done" for s in done["steps"])


def test_only_affected_teams_run_it(demo: TestClient):
    alert = changed(demo, "rename-amount")[0]
    sign_in(demo, "sam")  # Accounts: not affected
    assert demo.post(f"/api/alerts/{alert['id']}/runs").status_code == 403
    sign_in(demo, "raj")
    run = demo.post(f"/api/alerts/{alert['id']}/runs").json()["runs"][-1]
    sign_in(demo, "lena")  # the owner answers requests, but the readers apply the fix
    assert step(demo, run, "all").status_code == 403
    sign_in(demo, "raj")
    assert demo.post(f"/api/runs/{run['id']}/stop").json()["runs"][-1]["status"] == "stopped"
    assert step(demo, run, "all").status_code == 409


def test_nothing_to_run_when_nothing_reads_the_change(demo: TestClient):
    alert = changed(demo, "add-region")[0]
    sign_in(demo, "raj")
    assert demo.post(f"/api/alerts/{alert['id']}/runs").status_code in (403, 409)


def test_platforms_are_listed(demo: TestClient):
    sign_in(demo, "raj")
    body = demo.get("/api/platforms").json()
    assert {p["id"] for p in body["platforms"]} == {"data-access", "change-calendar", "data-quality"}


def test_a_failed_step_stops_the_run_and_leaves_nothing_half_done(
    demo: TestClient, engine: Engine, monkeypatch
):
    run = start(demo, "rename-amount")
    real = runs._execute

    def broken(conn, alert, s):
        if s["n"] == 2:
            conn.execute(tickets.update().values(suggestion="half"))
            raise RuntimeError("platform is down")
        return real(conn, alert, s)

    monkeypatch.setattr(runs, "_execute", broken)
    out = step(demo, run, "all").json()["runs"][-1]
    assert out["status"] == "stopped" and [s["status"] for s in out["steps"]] == [
        "done",
        "failed",
        "pending",
        "pending",
    ]
    with engine.connect() as conn:
        assert "half" not in conn.execute(select(tickets.c.suggestion)).scalars().all()
