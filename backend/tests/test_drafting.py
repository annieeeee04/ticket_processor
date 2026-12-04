"""Drafting tickets with Claude, using a fake Claude: no real API calls, no cost."""

import json
from collections.abc import Iterator
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, insert, select

from app import drafting
from app.config import settings
from app.seed import load_seed, seed
from app.tables import llm_usage
from tests.conftest import sign_in

SOURCES = load_seed()["sources"]

GOOD_PLAN = {
    "tickets": [
        {
            "key": "db",
            "area": "Database",
            "short": "Digest table",
            "title": "Create alert_digests table (account_id, sent_on, alert_ids)",
            "priority": "major",
            "reads": [{"source": "accounts", "columns": ["account_id"]}],
            "after": [],
            "acceptance": "One row per account per day.",
            "suggestion": "Unique index on (account_id, sent_on).",
        },
        {
            "key": "be",
            "area": "Backend",
            "short": "Digest sender",
            "title": "Daily job: send each account one Slack digest of its open alerts",
            "priority": "medium",
            "reads": [
                {"source": "notify_svc", "columns": ["POST /send"]},
                {"source": "accounts", "columns": ["admin_email"]},
            ],
            "after": ["db"],
            "acceptance": "One message per account per day, none when nothing is open.",
            "suggestion": "Reuse the alert email template.",
        },
        {
            "key": "fe",
            "area": "Frontend",
            "short": "Digest settings",
            "title": "Settings page: turn the daily digest on or off and pick the channel",
            "priority": "low",
            "reads": [],
            "after": ["be"],
            "acceptance": "Saved state shows after reload.",
            "suggestion": "Add a section to the notifications settings page.",
        },
    ]
}

BAD_PLAN = {
    "tickets": [
        {
            **GOOD_PLAN["tickets"][0],
            "reads": [{"source": "accounts", "columns": ["account_id", "plan_name"]}],
        },
        *GOOD_PLAN["tickets"][1:],
    ]
}


class FakeClaude:
    """Stands in for drafting.call_claude: returns queued plans and records every prompt."""

    def __init__(self, *plans, model="claude-opus-5-5", tokens=(4000, 1500)):
        self.plans = list(plans)
        self.prompts: list[str] = []
        self.model, self.tokens = model, tokens

    def __call__(self, system, prompt, schema, model):
        self.prompts.append(prompt)
        plan = self.plans.pop(0)
        if isinstance(plan, Exception):
            raise plan
        text = plan if isinstance(plan, str) else json.dumps(plan)
        return text, {"model": self.model, "input_tokens": self.tokens[0], "output_tokens": self.tokens[1]}


@pytest.fixture
def demo(engine: Engine, client: TestClient, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setattr(settings, "demo_writes", True)
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key-not-real")
    monkeypatch.setattr(settings, "claude_monthly_budget_usd", 5.0)
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
        conn.execute(llm_usage.delete())  # usage survives resets on purpose; tests start clean
    sign_in(client, "maya")  # Product: may submit and decide ideas
    yield client
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
        conn.execute(llm_usage.delete())


def new_idea(client: TestClient) -> dict:
    res = client.post(
        "/api/ideas",
        json={
            "title": "Slack digest for alerts",
            "pitch": "One daily Slack message.",
            "tags": ["notifications"],
        },
    )
    assert res.status_code == 201
    return res.json()


def usage_rows(engine: Engine) -> list:
    with engine.connect() as conn:
        return conn.execute(select(llm_usage).order_by(llm_usage.c.id)).all()


def test_drafting_saves_the_plan_inside_the_workflow_frame(demo: TestClient, engine: Engine, monkeypatch):
    fake = FakeClaude(GOOD_PLAN)
    monkeypatch.setattr(drafting, "call_claude", fake)
    idea = new_idea(demo)
    res = demo.post(f"/api/ideas/{idea['id']}/draft")
    assert res.status_code == 200, res.text
    drafted = res.json()

    tickets = drafted["tickets"]
    # Each ticket gets its team's next key after the demo data's highest (e.g. BE-10006).
    assert [t["id"] for t in tickets] == [
        "PM-10005",
        "DB-10003",
        "BE-10007",
        "FE-10005",
        "OPS-10009",
        "QA-10005",
        "OPS-10010",
    ]
    assert [t["area"] for t in tickets] == ["Idea", "Database", "Backend", "Frontend", "STG", "QA", "Prod"]
    after = {t["id"]: t.get("after") for t in tickets}
    assert after["DB-10003"] == ["PM-10005"]  # no prerequisites -> right after the Idea
    assert after["BE-10007"] == ["DB-10003"] and after["FE-10005"] == ["BE-10007"]
    assert after["OPS-10009"] == ["FE-10005"]  # STG after the only leaf
    assert after["QA-10005"] == ["OPS-10009"] and after["OPS-10010"] == ["QA-10005"]
    assert tickets[2]["uses"] == [
        {"source": "notify_svc", "columns": ["POST /send"]},
        {"source": "accounts", "columns": ["admin_email"]},
    ]
    assert all(t["project"] == "Slack digest for alerts" for t in tickets)
    assert drafted["draftedModel"] == "claude-opus-5-5"

    # The prompt carries the real catalog and a worked example.
    assert '"admin_email"' in fake.prompts[0] and "Custom color themes for invoice PDFs" in fake.prompts[0]

    rows = usage_rows(engine)
    assert len(rows) == 1 and rows[0].purpose == "draft_tickets" and rows[0].idea_id == idea["id"]
    assert rows[0].cost_usd == Decimal("0.04600")  # 4000 x $4/M + 1500 x $20/M
    log = demo.get("/api/events").json()[0]
    assert log["kind"] == "tickets.drafted" and "3 build tickets" in log["text"] and "$0.046" in log["text"]


def test_a_bad_plan_gets_one_retry_with_the_problems(demo: TestClient, engine: Engine, monkeypatch):
    fake = FakeClaude(BAD_PLAN, GOOD_PLAN)
    monkeypatch.setattr(drafting, "call_claude", fake)
    idea = new_idea(demo)
    assert demo.post(f"/api/ideas/{idea['id']}/draft").status_code == 200
    assert len(fake.prompts) == 2
    assert "accounts has no column plan_name" in fake.prompts[1]
    assert len(usage_rows(engine)) == 2


def test_two_bad_plans_save_nothing_but_still_count_the_cost(demo: TestClient, engine: Engine, monkeypatch):
    monkeypatch.setattr(drafting, "call_claude", FakeClaude(BAD_PLAN, "not json"))
    idea = new_idea(demo)
    res = demo.post(f"/api/ideas/{idea['id']}/draft")
    assert res.status_code == 422 and "plan_name" not in res.json()["detail"]  # 2nd problem: not JSON
    stored = next(i for i in demo.get("/api/ideas").json() if i["id"] == idea["id"])
    assert [t["id"] for t in stored["tickets"]] == ["PM-10005"] and "draftedModel" not in stored
    assert len(usage_rows(engine)) == 2  # committed even though the request failed
    assert demo.get("/api/events").json()[0]["kind"] == "draft.rejected"


def test_budget_cap_stops_calls_before_they_happen(demo: TestClient, engine: Engine, monkeypatch):
    fake = FakeClaude(GOOD_PLAN)
    monkeypatch.setattr(drafting, "call_claude", fake)
    with engine.begin() as conn:
        conn.execute(
            insert(llm_usage).values(
                purpose="draft_tickets", model="claude-opus-5-5", input_tokens=1, output_tokens=1, cost_usd=5
            )
        )
    idea = new_idea(demo)
    res = demo.post(f"/api/ideas/{idea['id']}/draft")
    assert res.status_code == 429 and "budget" in res.json()["detail"]
    assert fake.prompts == []
    budget = demo.get("/api/claude/budget").json()
    assert budget == {"configured": True, "model": "claude-opus-5-5", "spentUsd": 5.0, "capUsd": 5.0}


def test_reset_keeps_the_spend(demo: TestClient, engine: Engine, monkeypatch):
    monkeypatch.setattr(drafting, "call_claude", FakeClaude(GOOD_PLAN))
    idea = new_idea(demo)
    demo.post(f"/api/ideas/{idea['id']}/draft")
    assert demo.post("/api/sim/reset").status_code == 204
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(llm_usage)).scalar_one() == 1


def test_no_key_decided_idea_and_claude_errors(demo: TestClient, monkeypatch):
    monkeypatch.setattr(
        drafting, "call_claude", FakeClaude(drafting.ClaudeFailed("Claude declined to draft this idea."))
    )
    idea = new_idea(demo)
    assert demo.post(f"/api/ideas/{idea['id']}/draft").status_code == 502

    demo.post("/api/ideas/invoice-themes/decision", json={"decision": "pass"})
    assert demo.post("/api/ideas/invoice-themes/draft").status_code == 409
    assert demo.post("/api/ideas/no-such-idea/draft").status_code == 404

    monkeypatch.setattr(settings, "anthropic_api_key", "")
    assert demo.post(f"/api/ideas/{idea['id']}/draft").status_code == 503
    assert demo.get("/api/claude/budget").json()["configured"] is False


def test_drafted_tickets_publish_and_the_watcher_covers_them(demo: TestClient, monkeypatch):
    monkeypatch.setattr(drafting, "call_claude", FakeClaude(GOOD_PLAN))
    idea = new_idea(demo)
    demo.post(f"/api/ideas/{idea['id']}/draft")
    assert (
        demo.post(f"/api/ideas/{idea['id']}/decision", json={"decision": "go"}).json()["published"][1]
        == "DB-10003"
    )
    radar = {t["id"]: t for t in demo.get("/api/radar").json()["tickets"]}
    assert radar["DB-10003"]["status"] == "todo" and radar["PM-10005"]["status"] == "done"


# ── Validation rules ────────────────────────────────────────────────────────────


def plan_with(**changes) -> dict:
    t = {**GOOD_PLAN["tickets"][0], **changes}
    return {"tickets": [t, *GOOD_PLAN["tickets"][1:]]}


@pytest.mark.parametrize(
    ("plan", "problem"),
    [
        (plan_with(reads=[{"source": "warehouse", "columns": ["x"]}]), "unknown source 'warehouse'"),
        (plan_with(reads=[{"source": "accounts", "columns": []}]), "list the columns"),
        (plan_with(after=["db"]), "can't come after itself"),
        (plan_with(after=["ghost"]), "unknown ticket 'ghost'"),
        (plan_with(area="QA"), "area must be one of"),
        (plan_with(title="  "), "must not be empty"),
        ({"tickets": [{**GOOD_PLAN["tickets"][0], "key": f"t{i}"} for i in range(11)]}, "between 1 and 10"),
        ({"items": []}, "tickets array"),
    ],
)
def test_validation_catches(plan, problem):
    assert any(problem in p for p in drafting.validate(plan, SOURCES)), drafting.validate(plan, SOURCES)


def test_validation_catches_cycles():
    cyclic = plan_with(after=["fe"])  # db -> fe -> be -> db
    assert drafting.validate(cyclic, SOURCES) == ["The after links form a cycle."]


def test_good_plan_is_valid():
    assert drafting.validate(GOOD_PLAN, SOURCES) == []


# ── The real request shape (with a fake SDK client) ─────────────────────────────


class FakeSDK:
    calls: list[tuple[str, dict]] = []

    def __init__(self, **kwargs):
        response = SimpleNamespace(
            model="claude-opus-5-5",
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=10, output_tokens=20),
            content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text="{}")],
        )

        def create(kind):
            def _create(**req):
                FakeSDK.calls.append((kind, req))
                return response

            return _create

        self.messages = SimpleNamespace(create=create("messages"))
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create("beta")))


@pytest.mark.parametrize(("model", "kind"), [("claude-opus-5-5", "beta"), ("claude-haiku-5-5", "messages")])
def test_request_uses_structured_output_low_effort_and_fallback_where_supported(monkeypatch, model, kind):
    FakeSDK.calls = []
    monkeypatch.setattr(drafting.anthropic, "Anthropic", FakeSDK)
    schema = drafting.output_schema(SOURCES)
    text, usage = drafting.call_claude("system", "prompt", schema, model)
    assert text == "{}" and usage == {"model": "claude-opus-5-5", "input_tokens": 10, "output_tokens": 20}
    got_kind, req = FakeSDK.calls[0]
    assert got_kind == kind and req["model"] == model
    assert req["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": schema}}
    assert "thinking" not in req  # adaptive by default; "disabled" is rejected on these models
    if kind == "beta":
        assert req["fallbacks"] == "default" and req["betas"] == ["server-side-fallback-2026-07-01"]
    source_enum = schema["properties"]["tickets"]["items"]["properties"]["reads"]["items"]["properties"][
        "source"
    ]
    assert source_enum["enum"] == [s["id"] for s in SOURCES]


def test_refusal_is_reported(monkeypatch):
    class Refusing(FakeSDK):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            refused = SimpleNamespace(
                model="claude-opus-5-5",
                stop_reason="refusal",
                usage=SimpleNamespace(input_tokens=1, output_tokens=0),
                content=[],
            )
            self.beta = SimpleNamespace(messages=SimpleNamespace(create=lambda **req: refused))

    monkeypatch.setattr(drafting.anthropic, "Anthropic", Refusing)
    with pytest.raises(drafting.ClaudeFailed, match="declined"):
        drafting.call_claude("s", "p", {}, "claude-opus-5-5")
