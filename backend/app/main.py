import json
import time
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from mangum import Mangum
from sqlalchemy import Connection, Engine, select, text
from sqlalchemy.exc import SQLAlchemyError

from app import alerting, drafting, events, ideas, jobs, queries, slack
from app.config import settings
from app.db import get_engine
from app.schemas import (
    AlertOut,
    AssumptionIn,
    BudgetOut,
    DecisionIn,
    DecisionOut,
    EvaluationOut,
    EventOut,
    HealthOut,
    IdeaOut,
    ModelOut,
    NewIdeaIn,
    RadarOut,
    ResolveIn,
    ScanOut,
    TicketOut,
    UpstreamActionOut,
)
from app.seed import load_seed, seed
from app.tables import model_versions

app = FastAPI(
    title="Ticket Radar API",
    version=settings.app_version,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)
api = APIRouter(prefix="/api")


def engine_dep() -> Engine:
    try:
        return get_engine()
    except RuntimeError as err:  # DATABASE_URL missing: a deploy problem, not a client error
        raise HTTPException(status_code=503, detail=str(err)) from err


def connection(engine: Annotated[Engine, Depends(engine_dep)]) -> Iterator[Connection]:
    with engine.connect() as conn:
        yield conn


Conn = Annotated[Connection, Depends(connection)]


@api.get("/health", response_model=HealthOut, response_model_by_alias=True)
def health(engine: Annotated[Engine, Depends(engine_dep)]):
    database = "ok"
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        database = "unreachable"
    body = HealthOut(
        status="ok" if database == "ok" else "degraded",
        version=settings.app_version,
        commit=settings.app_commit,
        database=database,
    )
    return JSONResponse(body.model_dump(by_alias=True), status_code=200 if database == "ok" else 503)


@api.get("/radar", response_model=RadarOut, response_model_exclude_none=True)
def radar(conn: Conn):
    """Everything the radar draws on load: tables and services, tickets, past projects."""
    return RadarOut(
        sources=queries.fetch_sources(conn),
        tickets=queries.fetch_tickets(conn),
        history=queries.fetch_history(conn),
    )


@api.get("/tickets", response_model=list[TicketOut], response_model_exclude_none=True)
def list_tickets(conn: Conn):
    return queries.fetch_tickets(conn)


@api.get("/tickets/{ticket_id}", response_model=TicketOut, response_model_exclude_none=True)
def get_ticket(ticket_id: str, conn: Conn):
    found = queries.fetch_tickets(conn, ticket_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"No ticket {ticket_id}")
    return found[0]


# ── Watcher and alerts ──────────────────────────────────────────────────────────


def demo_writes_enabled() -> None:
    if not settings.demo_writes:
        raise HTTPException(status_code=403, detail="Write endpoints are turned off (DEMO_WRITES).")


DemoWrites = Depends(demo_writes_enabled)


@api.get("/alerts", response_model=list[AlertOut], response_model_exclude_none=True)
def get_alerts(conn: Conn):
    """Newest first."""
    return alerting.list_alerts(conn)


@api.post("/alerts/{alert_id}/resolve", response_model=AlertOut, dependencies=[DemoWrites])
def resolve_alert(alert_id: int, body: ResolveIn, engine: Annotated[Engine, Depends(engine_dep)]):
    try:
        with engine.begin() as conn:
            return alerting.resolve(conn, alert_id, body.action, via="radar", by="radar")
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except alerting.AlertConflict as err:
        raise HTTPException(status_code=409, detail=str(err)) from err


@api.post(
    "/watcher/scan", response_model=ScanOut, response_model_exclude_none=True, dependencies=[DemoWrites]
)
def scan_now(engine: Annotated[Engine, Depends(engine_dep)]):
    """Run the same scan the schedule runs. The radar calls this while it is open."""
    return jobs.run_scan(engine)


# ── Ideas and the activity log ──────────────────────────────────────────────────


def _idea_errors(fn):
    """Map the ideas module's errors to HTTP statuses."""
    try:
        return fn()
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except ideas.IdeaConflict as err:
        raise HTTPException(status_code=409, detail=str(err)) from err
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err


@api.get("/ideas", response_model=list[IdeaOut], response_model_exclude_none=True)
def list_ideas(conn: Conn):
    return ideas.list_ideas(conn)


@api.post(
    "/ideas",
    response_model=IdeaOut,
    response_model_exclude_none=True,
    status_code=201,
    dependencies=[DemoWrites],
)
def submit_idea(body: NewIdeaIn, engine: Annotated[Engine, Depends(engine_dep)]):
    with engine.begin() as conn:
        return _idea_errors(lambda: ideas.create_idea(conn, body.title, body.pitch, body.tags))


@api.post(
    "/ideas/{idea_id}/evaluate",
    response_model=EvaluationOut,
    response_model_exclude_none=True,
    dependencies=[DemoWrites],
)
def evaluate_idea(idea_id: str, engine: Annotated[Engine, Depends(engine_dep)]):
    """Score the idea now and store the evaluation (and its rules version)."""
    with engine.begin() as conn:
        return _idea_errors(lambda: ideas.evaluate(conn, idea_id))


@api.put(
    "/ideas/{idea_id}/assumptions/{position}",
    response_model=IdeaOut,
    response_model_exclude_none=True,
    dependencies=[DemoWrites],
)
def set_assumption(
    idea_id: str, position: int, body: AssumptionIn, engine: Annotated[Engine, Depends(engine_dep)]
):
    with engine.begin() as conn:
        return _idea_errors(lambda: ideas.set_assumption(conn, idea_id, position, body.confirmed))


@api.post(
    "/ideas/{idea_id}/decision",
    response_model=DecisionOut,
    response_model_exclude_none=True,
    dependencies=[DemoWrites],
)
def decide_idea(idea_id: str, body: DecisionIn, engine: Annotated[Engine, Depends(engine_dep)]):
    """Go publishes the drafted tickets; Go and Pass are final, Validate first is not."""
    with engine.begin() as conn:
        idea, published = _idea_errors(lambda: ideas.decide(conn, idea_id, body.decision))
        return DecisionOut(idea=idea, published=published)


@api.post(
    "/ideas/{idea_id}/draft",
    response_model=IdeaOut,
    response_model_exclude_none=True,
    dependencies=[DemoWrites],
)
def draft_idea(idea_id: str, engine: Annotated[Engine, Depends(engine_dep)]):
    """Claude drafts the build tickets; the plan is validated against the catalog before saving."""
    try:
        return drafting.draft_idea(engine, idea_id)
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except ideas.IdeaConflict as err:
        raise HTTPException(status_code=409, detail=str(err)) from err
    except drafting.NotConfigured as err:
        raise HTTPException(status_code=503, detail=str(err)) from err
    except drafting.BudgetExceeded as err:
        raise HTTPException(status_code=429, detail=str(err)) from err
    except drafting.DraftInvalid as err:
        raise HTTPException(status_code=422, detail=str(err)) from err
    except drafting.DraftError as err:
        raise HTTPException(status_code=502, detail=str(err)) from err


@api.get("/claude/budget", response_model=BudgetOut)
def claude_budget(conn: Conn):
    """Whether drafting is on, which model, and this month's spend against the cap."""
    return BudgetOut(**drafting.budget(conn))


@api.get("/models", response_model=list[ModelOut])
def list_models(conn: Conn):
    """Trained models, newest first, with their held-out results. The newest promoted one is used."""
    rows = conn.execute(
        select(
            model_versions.c.version,
            model_versions.c.name,
            model_versions.c.trained_at,
            model_versions.c.rows,
            model_versions.c.promoted,
            model_versions.c.metrics,
        ).order_by(model_versions.c.id.desc())
    ).all()
    return [ModelOut(**r._mapping) for r in rows]


@api.get("/events", response_model=list[EventOut], response_model_exclude_none=True)
def list_events(
    conn: Conn,
    limit: Annotated[int, Query(ge=1, le=events.MAX_PAGE)] = events.PAGE,
    q: Annotated[str | None, Query(max_length=200, description="Words that must all appear")] = None,
    since: datetime | None = None,
    until: datetime | None = None,
    actor: Literal["system", "agent", "you", "upstream"] | None = None,
    before: Annotated[int | None, Query(description="Older than this id: the next page")] = None,
    after: Annotated[int | None, Query(description="Newer than this id: only what's new")] = None,
):
    """The activity log, newest first, a page at a time, optionally filtered."""
    return events.list_events(
        conn, limit, q=q, since=since, until=until, actor=actor, before=before, after=after
    )


# ── Demo: the simulated upstream team ───────────────────────────────────────────


@api.get("/sim/upstream", response_model=list[UpstreamActionOut], response_model_exclude_none=True)
def get_upstream_actions(conn: Conn):
    return alerting.list_upstream_actions(conn)


@api.post(
    "/sim/upstream/{action_id}",
    response_model=list[UpstreamActionOut],
    response_model_exclude_none=True,
    dependencies=[DemoWrites],
)
def make_upstream_change(action_id: str, engine: Annotated[Engine, Depends(engine_dep)]):
    """Change the catalog as another team would. The watcher is not told."""
    try:
        with engine.begin() as conn:
            alerting.apply_upstream_action(conn, action_id)
    except alerting.UnknownAction as err:
        raise HTTPException(status_code=404, detail=f"No upstream action {err}") from err
    except alerting.AlertConflict as err:
        raise HTTPException(status_code=409, detail=str(err)) from err
    with engine.connect() as conn:
        return alerting.list_upstream_actions(conn)


@api.post("/sim/reset", status_code=204, dependencies=[DemoWrites])
def reset_demo(engine: Annotated[Engine, Depends(engine_dep)]):
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)


# ── Slack ───────────────────────────────────────────────────────────────────────


@api.post("/slack/actions")
async def slack_action(request: Request, engine: Annotated[Engine, Depends(engine_dep)]):
    """Approve / Hold clicks from Slack. Verified by Slack's signature, not by DEMO_WRITES."""
    if not settings.slack_signing_secret:
        raise HTTPException(status_code=503, detail="Slack is not configured.")
    body = await request.body()
    if not slack.signature_ok(
        settings.slack_signing_secret,
        request.headers.get("X-Slack-Request-Timestamp", ""),
        body,
        request.headers.get("X-Slack-Signature", ""),
        time.time(),
    ):
        raise HTTPException(status_code=401, detail="Bad Slack signature.")

    payload = json.loads(parse_qs(body.decode())["payload"][0])
    clicked = payload["actions"][0]
    action = {"alert_approve": "approve", "alert_hold": "hold"}.get(clicked.get("action_id"))
    if action is None:
        return JSONResponse({})  # e.g. the "Open radar" link button
    user = payload.get("user", {})
    by = user.get("username") or user.get("name") or user.get("id") or "slack"
    try:
        with engine.begin() as conn:
            alert = alerting.resolve(conn, int(clicked["value"]), action, via="slack", by=by)
        outcome = (
            f"✅ Approved by {by}: {alert.change['summary']}. Suggestions updated on {', '.join(alert.direct)}."
            if action == "approve"
            else f"⏸ Held by {by}: {alert.change['summary']}. Stays open; nothing is approved by default."
        )
    except (LookupError, alerting.AlertConflict) as err:
        outcome = f"Nothing changed: {err}"
    if payload.get("response_url"):
        slack.reply(payload["response_url"], outcome)
    return JSONResponse({})


app.include_router(api)

# Entry point for AWS Lambda behind API Gateway (HTTP API).
handler = Mangum(app, lifespan="off")
