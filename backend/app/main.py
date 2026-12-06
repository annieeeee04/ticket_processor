import json
import time
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import parse_qs

from fastapi import APIRouter, Cookie, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from mangum import Mangum
from sqlalchemy import Connection, Engine, select, text
from sqlalchemy.exc import SQLAlchemyError

from app import access, accounts, alerting, drafting, events, ideas, jobs, queries, runs, slack, tables
from app.access import Person
from app.config import settings
from app.db import get_engine
from app.schemas import (
    AccountDecisionIn,
    AccountRequestIn,
    AccountRequestOut,
    AccountSettingsOut,
    ActAsIn,
    AdminPeopleOut,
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
    PeopleOut,
    PersonOut,
    RadarOut,
    ReplyIn,
    RequestIn,
    ResolveIn,
    RunStepIn,
    ScanOut,
    SessionOut,
    SignInIn,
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


@app.exception_handler(access.Forbidden)
def forbidden(_request: Request, err: access.Forbidden):
    return JSONResponse({"detail": str(err)}, status_code=403)


def engine_dep() -> Engine:
    try:
        return get_engine()
    except RuntimeError as err:  # DATABASE_URL missing: a deploy problem, not a client error
        raise HTTPException(status_code=503, detail=str(err)) from err


def connection(engine: Annotated[Engine, Depends(engine_dep)]) -> Iterator[Connection]:
    with engine.connect() as conn:
        yield conn


Conn = Annotated[Connection, Depends(connection)]


def current_session(radar_person: Annotated[str | None, Cookie()] = None) -> access.Session | None:
    return access.verify(radar_person)


SessionDep = Annotated[access.Session | None, Depends(current_session)]


def current_person(session: SessionDep) -> Person | None:
    return session.person if session else None


def signed_in(session: SessionDep) -> Person:
    if session is None:
        raise HTTPException(status_code=401, detail="Sign in first (top right).")
    if session.person is None:
        raise HTTPException(
            status_code=403, detail="You are signed in as the admin: pick someone to act as first."
        )
    return session.person


Me = Annotated[Person, Depends(signed_in)]


def account_required(session: SessionDep) -> access.Session:
    """Reading the radar needs someone signed in too: it's an internal tool."""
    if session is None:
        raise HTTPException(status_code=401, detail="Sign in first.")
    return session


SignedIn = Depends(account_required)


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


@api.get("/radar", response_model=RadarOut, response_model_exclude_none=True, dependencies=[SignedIn])
def radar(conn: Conn):
    """Everything the radar draws on load: tables and services, tickets, past projects."""
    return RadarOut(
        sources=queries.fetch_sources(conn),
        tickets=queries.fetch_tickets(conn),
        history=queries.fetch_history(conn),
    )


@api.get(
    "/tickets", response_model=list[TicketOut], response_model_exclude_none=True, dependencies=[SignedIn]
)
def list_tickets(conn: Conn):
    return queries.fetch_tickets(conn)


@api.get(
    "/tickets/{ticket_id}",
    response_model=TicketOut,
    response_model_exclude_none=True,
    dependencies=[SignedIn],
)
def get_ticket(ticket_id: str, conn: Conn):
    found = queries.fetch_tickets(conn, ticket_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"No ticket {ticket_id}")
    return found[0]


# ── Who is signed in ────────────────────────────────────────────────────────────


def admin_only(session: SessionDep) -> access.Session:
    if session is None:
        raise HTTPException(status_code=401, detail="Sign in first (top right).")
    if not session.is_admin:
        raise HTTPException(status_code=403, detail="Only the admin can do this.")
    return session


Admin = Annotated[access.Session, Depends(admin_only)]


def pushed(engine: Engine, result, *what: str):
    """Return the result, after telling open pages what changed (app/live.py)."""
    jobs.push(engine, *what)
    return result


def _person_out(p: Person) -> PersonOut:
    return PersonOut(id=p.id, name=p.name, team=p.team, team_name=p.team_name, role=p.role)


def _session_out(session: access.Session | None, username: str | None = None) -> SessionOut:
    if session is None:
        return SessionOut()
    return SessionOut(
        account=username or session.account_id,
        is_admin=session.is_admin,
        me=_person_out(session.person) if session.person else None,
    )


def _set_cookie(request: Request, response: Response, value: str) -> None:
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(
        access.COOKIE,
        value,
        max_age=access.session_hours() * 3600,
        httponly=True,
        samesite="lax",
        secure=https,
    )


@api.get("/people", response_model=PeopleOut, response_model_exclude_none=True)
def people(session: SessionDep, engine: Annotated[Engine, Depends(engine_dep)]):
    """The teams and who is signed in. (The admin finds people with GET /api/admin/people.)"""
    username = None
    if session is not None:  # the username can change (Settings); the account id doesn't
        with engine.connect() as conn:
            username = conn.execute(
                select(tables.accounts.c.username).where(tables.accounts.c.id == session.account_id)
            ).scalar_one_or_none()
    out = _session_out(session, username)
    return PeopleOut(
        teams=list(access.TEAMS.values()),
        people=[],
        me=out.me,
        session=out,
        idle_minutes=access.idle_minutes(),
    )


@api.post("/session", response_model=SessionOut, response_model_exclude_none=True)
def sign_in(
    body: SignInIn, request: Request, response: Response, engine: Annotated[Engine, Depends(engine_dep)]
):
    """Sign in with a username and password. Five wrong passwords lock the account for 15 minutes."""
    failed = None
    with engine.begin() as conn:  # commit the failed-attempt count too, so the lockout counts
        try:
            row = accounts.sign_in(conn, body.username, body.password)
        except accounts.SignInFailed as err:
            failed = err
    if failed:
        raise HTTPException(status_code=failed.status, detail=str(failed))
    _set_cookie(request, response, access.sign(row.id, row.is_admin))
    return _session_out(access.verify(access.sign(row.id, row.is_admin)), row.username)


@api.post("/session/keepalive", status_code=204)
def keepalive(request: Request, response: Response):
    """The page calls this every few minutes while you use it, so the session doesn't end."""
    value = access.refreshed(request.cookies.get(access.COOKIE, ""))
    if value is None:
        raise HTTPException(status_code=401, detail="Signed out after a while without activity.")
    _set_cookie(request, response, value)


@api.delete("/session", status_code=204)
def sign_out(response: Response):
    response.delete_cookie(access.COOKIE)


def _refused(err: Exception) -> HTTPException:
    if isinstance(err, accounts.SignInFailed):
        return HTTPException(status_code=403, detail=str(err))
    return HTTPException(status_code=getattr(err, "status", 422), detail=str(err))


@api.get("/account/settings", response_model=AccountSettingsOut, response_model_exclude_none=True)
def account_settings(session: Annotated[access.Session, SignedIn], conn: Conn):
    """Your username, how many changes you have left, and your recent change requests."""
    return accounts.settings_of(conn, session.account_id, session.is_admin)


@api.post("/account/requests", response_model=AccountRequestOut, response_model_exclude_none=True)
def request_account_change(
    body: AccountRequestIn,
    session: Annotated[access.Session, SignedIn],
    engine: Annotated[Engine, Depends(engine_dep)],
):
    """Ask to change your username or password. The admin approves it before it applies."""
    try:
        with engine.begin() as conn:
            return accounts.request_change(
                conn,
                session.account_id,
                body.kind,
                body.current,
                new_username=body.username,
                new_password=body.password,
            )
    except (accounts.SignInFailed, accounts.RequestRefused) as err:
        raise _refused(err) from err


@api.post("/account/requests/{request_id}/cancel", status_code=204)
def cancel_account_request(
    request_id: int,
    session: Annotated[access.Session, SignedIn],
    engine: Annotated[Engine, Depends(engine_dep)],
):
    try:
        with engine.begin() as conn:
            accounts.cancel_request(conn, session.account_id, request_id)
    except accounts.RequestRefused as err:
        raise _refused(err) from err


@api.get("/admin/account-requests", response_model=list[AccountRequestOut], response_model_exclude_none=True)
def admin_account_requests(_admin: Admin, conn: Conn):
    """Username and password changes waiting for the admin, oldest first."""
    return accounts.pending_requests(conn)


@api.post(
    "/admin/account-requests/{request_id}", response_model=AccountRequestOut, response_model_exclude_none=True
)
def decide_account_request(
    request_id: int,
    body: AccountDecisionIn,
    _admin: Admin,
    engine: Annotated[Engine, Depends(engine_dep)],
):
    try:
        with engine.begin() as conn:
            return accounts.decide_request(conn, request_id, body.approve, body.note)
    except accounts.RequestRefused as err:
        raise _refused(err) from err


@api.get("/admin/people", response_model=AdminPeopleOut)
def admin_people(
    _admin: Admin,
    q: Annotated[str, Query(max_length=100)] = "",
    team: Annotated[str, Query(max_length=10)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Everyone the admin can act as, searched by name, role, team or username, a page at a time."""
    found = access.search_people(q, team)
    return AdminPeopleOut(total=len(found), people=[_person_out(p) for p in found[offset : offset + limit]])


@api.post("/admin/act-as", response_model=SessionOut, response_model_exclude_none=True)
def act_as(
    body: ActAsIn,
    admin: Admin,
    request: Request,
    response: Response,
    engine: Annotated[Engine, Depends(engine_dep)],
):
    """The admin acts as someone (or stops). Logged, and every action then names "by admin"."""
    if body.person_id is not None and body.person_id not in access.PEOPLE:
        raise HTTPException(status_code=404, detail=f"No person {body.person_id}")
    value = access.sign(admin.account_id, True, body.person_id)
    _set_cookie(request, response, value)
    with engine.begin() as conn:
        who = access.PEOPLE[body.person_id].label if body.person_id else None
        events.log(
            conn,
            "system",
            "admin.act_as",
            f"The admin is now acting as {who}." if who else "The admin stopped acting as anyone.",
            person=who,
        )
    return _session_out(access.verify(value))


# ── Watcher and alerts ──────────────────────────────────────────────────────────


def demo_writes_enabled() -> None:
    if not settings.demo_writes:
        raise HTTPException(status_code=403, detail="Write endpoints are turned off (DEMO_WRITES).")


DemoWrites = Depends(demo_writes_enabled)


@api.get("/alerts", response_model=list[AlertOut], response_model_exclude_none=True, dependencies=[SignedIn])
def get_alerts(conn: Conn):
    """Newest first."""
    return alerting.list_alerts(conn)


@api.post("/alerts/{alert_id}/resolve", response_model=AlertOut, dependencies=[DemoWrites])
def resolve_alert(alert_id: int, body: ResolveIn, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    with engine.begin() as conn:
        out = _alert_errors(
            lambda: alerting.resolve(conn, alert_id, body.action, via="radar", by=me.label, person=me)
        )
    return pushed(engine, out, "alerts", "log", "tickets")


def _alert_errors(fn):
    try:
        return fn()
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except alerting.AlertConflict as err:
        raise HTTPException(status_code=409, detail=str(err)) from err
    except ValueError as err:
        raise HTTPException(status_code=422, detail=str(err)) from err


@api.post("/alerts/{alert_id}/requests", response_model=AlertOut, dependencies=[DemoWrites])
def add_request(alert_id: int, body: RequestIn, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    """Ask the table's owner a question, or propose a fix for them to approve."""
    with engine.begin() as conn:
        out = _alert_errors(lambda: alerting.add_request(conn, alert_id, me, body.kind, body.text))
    return pushed(engine, out, "alerts", "log")


@api.post("/alerts/{alert_id}/runs", response_model=AlertOut, dependencies=[DemoWrites])
def start_run(alert_id: int, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    """The agent plans the steps to apply the fix (from a playbook: no model, no tokens). Nothing runs yet."""
    with engine.begin() as conn:
        _run_errors(lambda: runs.start(conn, alert_id, me))
        out = alerting.get_alert(conn, alert_id)
    return pushed(engine, out, "alerts", "log")


@api.post("/runs/{run_id}/steps", response_model=AlertOut, dependencies=[DemoWrites])
def advance_run(run_id: int, body: RunStepIn, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    """Approve the next step (run), skip it, or let the agent do all remaining steps."""
    with engine.begin() as conn:
        run = _run_errors(lambda: runs.advance(conn, run_id, me, body.action, body.step))
        out = alerting.get_alert(conn, run["alertId"])
    return pushed(engine, out, "alerts", "log", "tickets")


@api.post("/runs/{run_id}/stop", response_model=AlertOut, dependencies=[DemoWrites])
def stop_run(run_id: int, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    with engine.begin() as conn:
        run = _run_errors(lambda: runs.stop(conn, run_id, me))
        out = alerting.get_alert(conn, run["alertId"])
    return pushed(engine, out, "alerts", "log")


@api.get("/platforms", dependencies=[SignedIn])
def platforms():
    """The internal platforms the agent knows and its playbooks (seed/platforms.json)."""
    return {"platforms": list(runs.PLATFORMS.values()), "playbooks": runs.PLAYBOOKS}


def _run_errors(fn):
    try:
        return fn()
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err
    except runs.RunConflict as err:
        raise HTTPException(status_code=409, detail=str(err)) from err


@api.post(
    "/alerts/{alert_id}/requests/{request_id}/reply", response_model=AlertOut, dependencies=[DemoWrites]
)
def reply_to_request(
    alert_id: int, request_id: int, body: ReplyIn, me: Me, engine: Annotated[Engine, Depends(engine_dep)]
):
    """The owning team answers a question, or approves or rejects a proposed fix."""
    with engine.begin() as conn:
        out = _alert_errors(lambda: alerting.reply(conn, alert_id, request_id, me, body.decision, body.text))
    return pushed(engine, out, "alerts", "log", "tickets")


@api.post(
    "/watcher/scan",
    response_model=ScanOut,
    response_model_exclude_none=True,
    dependencies=[DemoWrites, SignedIn],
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


@api.get("/ideas", response_model=list[IdeaOut], response_model_exclude_none=True, dependencies=[SignedIn])
def list_ideas(conn: Conn):
    return ideas.list_ideas(conn)


@api.post(
    "/ideas",
    response_model=IdeaOut,
    response_model_exclude_none=True,
    status_code=201,
    dependencies=[DemoWrites],
)
def submit_idea(body: NewIdeaIn, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    access.require_product(me, "submit ideas")
    with engine.begin() as conn:
        out = _idea_errors(lambda: ideas.create_idea(conn, body.title, body.pitch, body.tags, by=me.label))
    return pushed(engine, out, "ideas", "log")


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
    idea_id: str, position: int, body: AssumptionIn, me: Me, engine: Annotated[Engine, Depends(engine_dep)]
):
    access.require_product(me, "confirm assumptions")
    with engine.begin() as conn:
        out = _idea_errors(lambda: ideas.set_assumption(conn, idea_id, position, body.confirmed, by=me.label))
    return pushed(engine, out, "ideas", "log")


@api.post(
    "/ideas/{idea_id}/decision",
    response_model=DecisionOut,
    response_model_exclude_none=True,
    dependencies=[DemoWrites],
)
def decide_idea(idea_id: str, body: DecisionIn, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    """Go publishes the drafted tickets; Go and Pass are final, Validate first is not."""
    access.require_product(me, "decide on ideas")
    with engine.begin() as conn:
        idea, published = _idea_errors(lambda: ideas.decide(conn, idea_id, body.decision, by=me.label))
    return pushed(engine, DecisionOut(idea=idea, published=published), "ideas", "log", "tickets")


@api.post(
    "/ideas/{idea_id}/draft",
    response_model=IdeaOut,
    response_model_exclude_none=True,
    dependencies=[DemoWrites],
)
def draft_idea(idea_id: str, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    """Claude drafts the build tickets; the plan is validated against the catalog before saving."""
    access.require_product(me, "ask Claude to draft tickets")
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


@api.get("/claude/budget", response_model=BudgetOut, dependencies=[SignedIn])
def claude_budget(conn: Conn):
    """Whether drafting is on, which model, and this month's spend against the cap."""
    return BudgetOut(**drafting.budget(conn))


@api.get("/models", response_model=list[ModelOut], dependencies=[SignedIn])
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


@api.get("/events", response_model=list[EventOut], response_model_exclude_none=True, dependencies=[SignedIn])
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


@api.get(
    "/sim/upstream",
    response_model=list[UpstreamActionOut],
    response_model_exclude_none=True,
    dependencies=[SignedIn],
)
def get_upstream_actions(conn: Conn):
    return alerting.list_upstream_actions(conn)


@api.post(
    "/sim/upstream/{action_id}",
    response_model=list[UpstreamActionOut],
    response_model_exclude_none=True,
    dependencies=[DemoWrites],
)
def make_upstream_change(action_id: str, me: Me, engine: Annotated[Engine, Depends(engine_dep)]):
    """Change the catalog as the owning team would (you must be on it). The watcher is not told."""
    try:
        with engine.begin() as conn:
            alerting.apply_upstream_action(conn, action_id, person=me)
    except alerting.UnknownAction as err:
        raise HTTPException(status_code=404, detail=f"No upstream action {err}") from err
    except alerting.AlertConflict as err:
        raise HTTPException(status_code=409, detail=str(err)) from err
    # Event-driven: the change itself triggers the scan, so nobody has to poll for it.
    jobs.run_scan(engine)
    with engine.connect() as conn:
        actions = alerting.list_upstream_actions(conn)
    return pushed(engine, actions, "sim", "sources", "log")


@api.post("/sim/reset", status_code=204, dependencies=[DemoWrites, SignedIn])
def reset_demo(engine: Annotated[Engine, Depends(engine_dep)]):
    with engine.begin() as conn:
        seed(conn, load_seed(), reset=True)
    jobs.push(engine, "all")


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
