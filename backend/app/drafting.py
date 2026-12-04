"""Draft an idea's tickets with Claude, validated against the real catalog.

Claude writes only the build tickets (Database, Data platform, Data pipeline, Backend,
Frontend). The frame around them is fixed code, so every plan follows the team's workflow:
the idea's own Idea ticket first, then STG -> QA -> Prod after the build tickets.

Nothing Claude writes is trusted as is: structured outputs restrict tables to the catalog,
and the plan is then checked for real column names, known "after" keys and no cycles. A plan
that fails gets one retry with the problems listed; if it still fails, nothing is saved.
Every call is metered in llm_usage, and calls stop once the month's budget is spent.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import anthropic
from sqlalchemy import Connection, Engine, func, insert, select, update

from app import events, ideas, queries
from app.config import settings
from app.tables import ideas as ideas_table
from app.tables import llm_usage
from app.ticket_keys import key_maker

BUILD_AREAS = ("Database", "Data platform", "Data pipeline", "Backend", "Frontend")
PRIORITIES = ("major", "medium", "low")
MAX_BUILD_TICKETS = 10
ATTEMPTS = 2

# USD per million tokens (input, output); thinking tokens bill as output.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
# Models that accept server-side refusal fallbacks (fallbacks="default").
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}


class DraftError(Exception):
    pass


class NotConfigured(DraftError):
    pass


class BudgetExceeded(DraftError):
    pass


class ClaudeFailed(DraftError):
    pass


class DraftInvalid(DraftError):
    def __init__(self, problems: list[str]):
        super().__init__("Claude's plan failed validation twice: " + "; ".join(problems))
        self.problems = problems


SYSTEM = """You are a technical program manager at a B2B SaaS company. You turn an approved product idea into engineering tickets that developers can pick up without a meeting.

Write only the build tickets. Each one has exactly one area:
- Database: schema and migrations in our own Postgres
- Data platform: access, clusters and pipelines owned by the data platform team
- Data pipeline: scheduled jobs that read upstream tables and write our own tables
- Backend: services and APIs
- Frontend: pages and components

Rules:
- Each ticket is one piece of work one person can finish in a few days. Prefer 3 to 7 tickets; never more than 10.
- "title" says exactly what to build, including table, endpoint or page names. "short" is 2 to 4 words.
- "reads" lists every upstream table or service the ticket reads, with the exact column names, chosen only from the catalog. Tables the plan creates itself are not upstream: don't list them in "reads".
- "after" lists the keys of tickets that must finish first. No cycles. Leave it empty if the ticket can start right away.
- "acceptance" is one checkable sentence. "suggestion" is one practical implementation hint.
- Do not write Idea, STG, QA or Prod tickets: they are added automatically."""


def output_schema(sources: list[dict]) -> dict:
    ticket = {
        "type": "object",
        "properties": {
            "key": {"type": "string"},
            "area": {"type": "string", "enum": list(BUILD_AREAS)},
            "short": {"type": "string"},
            "title": {"type": "string"},
            "priority": {"type": "string", "enum": list(PRIORITIES)},
            "reads": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "enum": [s["id"] for s in sources]},
                        "columns": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["source", "columns"],
                    "additionalProperties": False,
                },
            },
            "after": {"type": "array", "items": {"type": "string"}},
            "acceptance": {"type": "string"},
            "suggestion": {"type": "string"},
        },
        "required": [
            "key",
            "area",
            "short",
            "title",
            "priority",
            "reads",
            "after",
            "acceptance",
            "suggestion",
        ],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {"tickets": {"type": "array", "items": ticket}},
        "required": ["tickets"],
        "additionalProperties": False,
    }


def _example() -> dict:
    """A worked example from the seed (invoice themes), in the output format."""
    seeded = next(i for i in ideas.load_seed_ideas() if i["id"] == "invoice-themes")
    build = [t for t in seeded["tickets"] if t["area"] in BUILD_AREAS]
    return {
        "idea": {"title": seeded["title"], "pitch": seeded["pitch"]},
        "plan": {
            "tickets": [
                {
                    "key": t["id"],
                    "area": t["area"],
                    "short": t["short"],
                    "title": t["title"],
                    "priority": t["priority"],
                    "reads": t["uses"],
                    "after": [a for a in t.get("after", []) if a in {b["id"] for b in build}],
                    "acceptance": t["acceptance"],
                    "suggestion": t["suggestion"],
                }
                for t in build
            ]
        },
    }


def build_prompt(idea: dict, sources: list[dict], problems: list[str] | None = None) -> str:
    catalog = [
        {"id": s["id"], "name": s["name"], "system": s["system"], "columns": s["columns"]} for s in sources
    ]
    parts = [
        "Catalog of upstream tables and services (the only ones a ticket may read):",
        json.dumps(catalog, indent=2),
        "Example of a good plan for another idea:",
        json.dumps(_example(), indent=2),
        "Idea to plan:",
        json.dumps({"title": idea["title"], "pitch": idea["pitch"], "tags": idea["tags"]}, indent=2),
    ]
    if problems:
        parts += [
            "Your previous plan had these problems. Fix all of them:",
            "\n".join(f"- {p}" for p in problems),
        ]
    return "\n\n".join(parts)


def validate(plan: Any, sources: list[dict]) -> list[str]:
    """Everything that would make the plan wrong or unbuildable. Empty means valid."""
    if not isinstance(plan, dict) or not isinstance(plan.get("tickets"), list):
        return ["The answer must be an object with a tickets array."]
    tickets = plan["tickets"]
    problems: list[str] = []
    if not 1 <= len(tickets) <= MAX_BUILD_TICKETS:
        problems.append(f"Write between 1 and {MAX_BUILD_TICKETS} build tickets (got {len(tickets)}).")
    keys = [t.get("key") for t in tickets]
    if len(set(keys)) != len(keys):
        problems.append("Ticket keys must be unique.")
    columns = {s["id"]: set(s["columns"]) for s in sources}
    for t in tickets:
        k = t.get("key")
        if t.get("area") not in BUILD_AREAS:
            problems.append(f"{k}: area must be one of {', '.join(BUILD_AREAS)}.")
        if t.get("priority") not in PRIORITIES:
            problems.append(f"{k}: priority must be major, medium or low.")
        if not str(t.get("title", "")).strip() or not str(t.get("short", "")).strip():
            problems.append(f"{k}: title and short must not be empty.")
        for r in t.get("reads", []):
            if r.get("source") not in columns:
                problems.append(f"{k}: reads unknown source {r.get('source')!r}.")
                continue
            missing = [c for c in r.get("columns", []) if c not in columns[r["source"]]]
            if missing:
                problems.append(
                    f"{k}: {r['source']} has no column {', '.join(missing)} "
                    f"(it has {', '.join(sorted(columns[r['source']]))})."
                )
            if not r.get("columns"):
                problems.append(f"{k}: list the columns it reads from {r['source']}.")
        for a in t.get("after", []):
            if a == k:
                problems.append(f"{k}: a ticket can't come after itself.")
            elif a not in keys:
                problems.append(f"{k}: after refers to unknown ticket {a!r}.")
    if not problems and _has_cycle(tickets):
        problems.append("The after links form a cycle.")
    return problems


def _has_cycle(tickets: list[dict]) -> bool:
    graph = {t["key"]: list(t.get("after", [])) for t in tickets}
    state: dict[str, int] = {}  # 1 visiting, 2 done

    def visit(k: str) -> bool:
        if state.get(k) == 1:
            return True
        if state.get(k) == 2:
            return False
        state[k] = 1
        if any(visit(a) for a in graph.get(k, [])):
            return True
        state[k] = 2
        return False

    return any(visit(k) for k in graph)


def to_drafts(plan: dict, idea_ticket: dict, project: str, next_key: Callable[[str], str]) -> list[dict]:
    """Wrap Claude's build tickets in the fixed frame: Idea first, STG -> QA -> Prod last.
    next_key gives each ticket its team's next key (app.ticket_keys)."""
    ids = {t["key"]: next_key(t["area"]) for t in plan["tickets"]}
    build = []
    for t in plan["tickets"]:
        uses: dict[str, list[str]] = {}
        for r in t["reads"]:
            uses.setdefault(r["source"], [])
            uses[r["source"]] += [c for c in r["columns"] if c not in uses[r["source"]]]
        build.append(
            {
                "id": ids[t["key"]],
                "project": project,
                "area": t["area"],
                "short": t["short"].strip(),
                "title": t["title"].strip(),
                "priority": t["priority"],
                "uses": [{"source": s, "columns": c} for s, c in uses.items()],
                "after": [ids[a] for a in t["after"]] or [idea_ticket["id"]],
                "acceptance": t["acceptance"].strip(),
                "suggestion": t["suggestion"].strip(),
            }
        )
    depended_on = {a for t in build for a in t["after"]}
    leaves = [t["id"] for t in build if t["id"] not in depended_on]
    stg, qa, prod = next_key("STG"), next_key("QA"), next_key("Prod")
    release = [
        {
            "id": stg,
            "project": project,
            "area": "STG",
            "short": "Deploy to staging",
            "title": "Deploy all changes to staging and run smoke tests",
            "priority": "medium",
            "uses": [{"source": "staging_env", "columns": ["POST /deploy"]}],  # the DevOps deploy hook
            "after": leaves,
            "acceptance": "Smoke tests pass on staging.",
            "suggestion": "Deploy behind a feature flag that is off by default.",
        },
        {
            "id": qa,
            "project": project,
            "area": "QA",
            "short": "QA sign-off",
            "title": "QA on staging: run the test plan and regression suite, then sign off",
            "priority": "medium",
            "uses": [],
            "after": [stg],
            "acceptance": "No open major bugs; QA sign-off recorded.",
            "suggestion": "Write the test plan from each ticket’s acceptance criteria.",
        },
        {
            "id": prod,
            "project": project,
            "area": "Prod",
            "short": "Release to prod",
            "title": "Release to production, turn on the feature flag, monitor for 24 hours",
            "priority": "major",
            "uses": [],
            "after": [qa],
            "acceptance": "No error-rate increase in the 24 hours after release.",
            "suggestion": "Roll out to 10% of accounts first.",
        },
    ]
    return [idea_ticket, *build, *release]


# ── Calling Claude ──────────────────────────────────────────────────────────────


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    price_in, price_out = PRICES.get(model, PRICES["claude-opus-5-5"])  # unknown: assume the dearest
    return (
        Decimal(input_tokens) * Decimal(str(price_in)) + Decimal(output_tokens) * Decimal(str(price_out))
    ) / 1_000_000


def call_claude(system: str, prompt: str, schema: dict, model: str) -> tuple[str, dict]:
    """One Messages API call with structured output. Returns (json text, usage)."""
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key, timeout=120.0, max_retries=2)
    request = {
        "model": model,
        "max_tokens": 16000,
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
        # Adaptive thinking is on by default; drafting is routine work, so keep it light.
        "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}},
    }
    try:
        if model in FALLBACK_MODELS:
            # If a safety classifier declines, the API retries on a fallback model in the same call.
            response = client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **request
            )
        else:
            response = client.messages.create(**request)
    except anthropic.AuthenticationError as err:
        raise NotConfigured("The Claude API key was rejected.") from err
    except anthropic.RateLimitError as err:
        raise ClaudeFailed("Claude is rate limited right now; try again in a minute.") from err
    except anthropic.APIConnectionError as err:
        raise ClaudeFailed("Couldn't reach the Claude API.") from err
    except anthropic.APIStatusError as err:
        raise ClaudeFailed(f"Claude API error {err.status_code}: {err.message}") from err

    usage = {
        "model": response.model,
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }
    if response.stop_reason == "refusal":
        raise ClaudeFailed("Claude declined to draft this idea.")
    if response.stop_reason == "max_tokens":
        raise ClaudeFailed("Claude's plan was cut off before it finished.")
    text = next((b.text for b in response.content if b.type == "text"), None)
    if text is None:
        raise ClaudeFailed("Claude returned no plan.")
    return text, usage


# ── Budget ──────────────────────────────────────────────────────────────────────


def spent_this_month(conn: Connection) -> Decimal:
    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return Decimal(
        conn.execute(
            select(func.coalesce(func.sum(llm_usage.c.cost_usd), 0)).where(llm_usage.c.at >= start)
        ).scalar_one()
    )


def _check_budget(conn: Connection) -> None:
    cap = Decimal(str(settings.claude_monthly_budget_usd))
    spent = spent_this_month(conn)
    if spent >= cap:
        raise BudgetExceeded(
            f"This month's Claude budget is used up (${spent:.2f} of ${cap:.2f}). "
            "Raise CLAUDE_MONTHLY_BUDGET_USD or wait until next month."
        )


# ── The whole step ──────────────────────────────────────────────────────────────


def draft_idea(engine: Engine, idea_id: str) -> ideas.IdeaOut:
    """Ask Claude for the idea's build tickets, validate them, and save the full plan as its drafts.

    Each call's usage is committed on its own, before anything else can fail: those tokens
    were paid for whether or not the plan is saved, so they always count against the budget.
    """
    if not settings.anthropic_api_key:
        raise NotConfigured("Set ANTHROPIC_API_KEY to draft tickets with Claude.")
    with engine.connect() as conn:
        idea = ideas.get_idea(conn, idea_id)
        sources = [s.model_dump(by_alias=True, exclude_none=True) for s in queries.fetch_sources(conn)]
    if idea.decision in ("go", "pass"):
        raise ideas.IdeaConflict(f"“{idea.title}” is already decided ({idea.decision}).")
    idea_ticket = next((t for t in idea.tickets if t["area"] == "Idea"), None)
    if idea_ticket is None:
        raise DraftError("This idea has no Idea ticket to build on.")

    schema = output_schema(sources)
    shaped = {"title": idea.title, "pitch": idea.pitch, "tags": idea.tags}
    problems: list[str] | None = None
    plan: Any = None
    tokens_in = tokens_out = 0
    total = Decimal(0)
    model_used = settings.draft_model

    for _ in range(ATTEMPTS):
        with engine.connect() as conn:
            _check_budget(conn)
        text, usage = call_claude(
            SYSTEM, build_prompt(shaped, sources, problems), schema, settings.draft_model
        )
        cost = cost_usd(usage["model"], usage["input_tokens"], usage["output_tokens"])
        with engine.begin() as conn:
            conn.execute(
                insert(llm_usage).values(
                    purpose="draft_tickets",
                    idea_id=idea_id,
                    model=usage["model"],
                    input_tokens=usage["input_tokens"],
                    output_tokens=usage["output_tokens"],
                    cost_usd=cost,
                )
            )
        model_used = usage["model"]
        tokens_in += usage["input_tokens"]
        tokens_out += usage["output_tokens"]
        total += cost
        try:
            plan = json.loads(text)
        except json.JSONDecodeError:
            problems = ["The answer was not valid JSON."]
            continue
        problems = validate(plan, sources)
        if not problems:
            break

    if problems:
        with engine.begin() as conn:
            events.log(
                conn,
                "agent",
                "draft.rejected",
                f"Claude's plan for “{idea.title}” failed validation and was not saved "
                f"(${total:.3f} spent): {'; '.join(problems[:3])}",
                subject_type="idea",
                subject_id=idea_id,
            )
        raise DraftInvalid(problems)

    with engine.begin() as conn:
        drafts = to_drafts(plan, idea_ticket, idea.project, key_maker(conn))
        # Re-check inside the write: someone may have decided the idea while Claude was thinking.
        if ideas.get_idea(conn, idea_id).decision in ("go", "pass"):
            raise ideas.IdeaConflict(f"“{idea.title}” was decided while drafting; the plan was not saved.")
        conn.execute(
            update(ideas_table)
            .where(ideas_table.c.id == idea_id)
            .values(drafts=drafts, drafted_model=model_used, drafted_at=func.now())
        )
        events.log(
            conn,
            "agent",
            "tickets.drafted",
            f"Drafted {len(drafts) - 4} build tickets for “{idea.title}” with {model_used} "
            f"({tokens_in:,} input + {tokens_out:,} output tokens, ${total:.3f}); "
            "added STG, QA and Prod. Checked every table and column against the catalog.",
            subject_type="idea",
            subject_id=idea_id,
        )
        return ideas.get_idea(conn, idea_id)


def budget(conn: Connection) -> dict:
    return {
        "configured": bool(settings.anthropic_api_key),
        "model": settings.draft_model,
        "spent_usd": float(spent_this_month(conn)),
        "cap_usd": settings.claude_monthly_budget_usd,
    }
