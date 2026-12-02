"""Ideas end to end: submit, evaluate, confirm assumptions, decide. Every step is stored and logged."""

import json
import re
from typing import Any

from sqlalchemy import Connection, func, insert, select, update

from app import effort, events, queries
from app.config import REPO_ROOT
from app.evaluate import MODEL_VERSION, evaluate_idea
from app.schemas import AssumptionOut, EvaluationOut, IdeaOut
from app.tables import (
    assumptions,
    decisions,
    evaluations,
    ideas,
    projects,
    ticket_dependencies,
    ticket_reads,
    tickets,
)

IDEAS_FILE = REPO_ROOT / "seed" / "ideas.json"
REC_WORD = {
    "go": "Go",
    "validate": "Validate first",
    "pass": "Pass",
    "insufficient": "Not enough information",
}


class IdeaConflict(Exception):
    pass


def load_seed_ideas() -> list[dict[str, Any]]:
    return json.loads(IDEAS_FILE.read_text())


def insert_idea(conn: Connection, idea: dict[str, Any], *, project: str, origin: str) -> None:
    order = conn.execute(select(func.coalesce(func.max(ideas.c.sort_order) + 1, 0))).scalar_one()
    conn.execute(
        insert(ideas).values(
            id=idea["id"],
            title=idea["title"],
            pitch=idea["pitch"],
            tags=idea["tags"],
            project=project,
            drafts=idea["tickets"],
            origin=origin,
            sort_order=order,
        )
    )
    for pos, a in enumerate(idea["assumptions"]):
        conn.execute(
            insert(assumptions).values(
                idea_id=idea["id"], position=pos, text=a["text"], owner_role=a["owner"]
            )
        )


def seed_ideas(conn: Connection) -> int:
    seeded = load_seed_ideas()
    for idea in seeded:
        project = idea["tickets"][0]["project"] if idea["tickets"] else idea["title"]
        insert_idea(conn, idea, project=project, origin="seed")
    return len(seeded)


# ── Reading ─────────────────────────────────────────────────────────────────────


def _evaluation_out(row) -> EvaluationOut:
    return EvaluationOut(
        id=row.id,
        model_version=row.model_version,
        revenue=None if row.revenue_low is None else {"low": row.revenue_low, "high": row.revenue_high},
        weeks=None if row.weeks is None else float(row.weeks),
        weeks_p90=None if row.weeks_p90 is None else float(row.weeks_p90),
        effort=row.effort,
        feasibility=row.feasibility,
        recommendation=row.recommendation,
        reason=row.reason,
        risks=list(row.risks),
        similar=row.similar,
        created_at=row.created_at,
    )


def list_ideas(conn: Connection, idea_id: str | None = None) -> list[IdeaOut]:
    q = select(ideas).order_by(ideas.c.sort_order)
    if idea_id is not None:
        q = q.where(ideas.c.id == idea_id)
    out = []
    for row in conn.execute(q):
        asm = conn.execute(
            select(assumptions).where(assumptions.c.idea_id == row.id).order_by(assumptions.c.position)
        ).all()
        ev = conn.execute(
            select(evaluations)
            .where(evaluations.c.idea_id == row.id)
            .order_by(evaluations.c.id.desc())
            .limit(1)
        ).first()
        dec = conn.execute(
            select(decisions.c.decision)
            .where(decisions.c.idea_id == row.id)
            .order_by(decisions.c.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        out.append(
            IdeaOut(
                id=row.id,
                title=row.title,
                pitch=row.pitch,
                tags=list(row.tags),
                project=row.project,
                assumptions=[
                    AssumptionOut(
                        text=a.text,
                        owner=a.owner_role,
                        confirmed=a.confirmed_at is not None,
                        confirmed_by=a.confirmed_by,
                    )
                    for a in asm
                ],
                tickets=row.drafts,
                origin=row.origin,
                decision=dec,
                evaluation=_evaluation_out(ev) if ev else None,
                drafted_model=row.drafted_model,
            )
        )
    return out


def get_idea(conn: Connection, idea_id: str) -> IdeaOut:
    found = list_ideas(conn, idea_id)
    if not found:
        raise LookupError(f"No idea {idea_id}")
    return found[0]


# ── Writing ─────────────────────────────────────────────────────────────────────


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "idea"


def _ticket_prefix(conn: Connection, title: str) -> str:
    """Two capital letters from the title (e.g. 'Slack digest' -> SD), unique among ticket ids."""
    words = re.findall(r"[A-Za-z0-9]+", title)
    base = ("".join(w[0] for w in words[:2]) or "ID").upper().ljust(2, "X")
    taken = {r[0].split("-")[0] for r in conn.execute(select(tickets.c.id))}
    for d in conn.execute(select(ideas.c.drafts)):
        taken |= {t["id"].split("-")[0] for t in d[0]}
    prefix, n = base, 2
    while prefix in taken:
        prefix, n = f"{base}{n}", n + 1
    return prefix


def create_idea(conn: Connection, title: str, pitch: str, tags: list[str], by: str = "radar") -> IdeaOut:
    """A new idea from the console. Its ticket plan starts with just the Idea ticket; drafting
    the build tickets is milestone 4 (Claude)."""
    title, pitch = title.strip(), pitch.strip()
    clean_tags = list(dict.fromkeys(t.strip().lower() for t in tags if t.strip()))
    if not clean_tags:
        raise ValueError("Give the idea at least one tag.")
    base, idea_id, n = _slug(title), _slug(title), 2
    while conn.execute(select(ideas.c.id).where(ideas.c.id == idea_id)).first():
        idea_id, n = f"{base}-{n}", n + 1
    prefix = _ticket_prefix(conn, title)
    idea_ticket = {
        "id": f"{prefix}-0",
        "project": title,
        "area": "Idea",
        "short": "Idea approved",
        "title": f"Idea: {title}. PM and TPM agree on scope and expected revenue.",
        "priority": "major",
        "uses": [],
        "acceptance": "Decision recorded with revenue estimate and assumptions.",
        "suggestion": "Use the decision card as the record.",
    }
    insert_idea(
        conn,
        {
            "id": idea_id,
            "title": title,
            "pitch": pitch,
            "tags": clean_tags,
            "assumptions": [],
            "tickets": [idea_ticket],
        },
        project=title,
        origin="radar",
    )
    events.log(
        conn,
        "you",
        "idea.submitted",
        f"Submitted idea: {title}",
        via="radar",
        subject_type="idea",
        subject_id=idea_id,
    )
    return get_idea(conn, idea_id)


def _confirmed(conn: Connection, idea_id: str) -> list[bool]:
    rows = conn.execute(
        select(assumptions.c.confirmed_at)
        .where(assumptions.c.idea_id == idea_id)
        .order_by(assumptions.c.position)
    )
    return [r[0] is not None for r in rows]


def evaluate(conn: Connection, idea_id: str, *, log: bool = True) -> EvaluationOut:
    """Score the idea against past projects and the current catalog, and store the result."""
    idea = get_idea(conn, idea_id)
    confirmed = _confirmed(conn, idea_id)
    history = [p.model_dump(by_alias=True) for p in queries.fetch_history(conn)]
    catalog = [s.model_dump(by_alias=True, exclude_none=True) for s in queries.fetch_sources(conn)]
    shaped = {
        "tags": idea.tags,
        "tickets": idea.tickets,
        "assumptions": [{"text": a.text, "owner": a.owner} for a in idea.assumptions],
    }
    model = effort.active_model(conn)
    estimate = None
    if model is not None:
        version, trees = model
        found = effort.estimate_effort(trees, idea.tickets, catalog)
        estimate = {"model": version, **found} if found else None
    ev = evaluate_idea(shaped, history, catalog, confirmed, estimate)
    row = conn.execute(
        insert(evaluations)
        .values(
            idea_id=idea_id,
            model_version=f"{MODEL_VERSION} + {estimate['model']}" if estimate else MODEL_VERSION,
            revenue_low=ev["revenue"]["low"] if ev["revenue"] else None,
            revenue_high=ev["revenue"]["high"] if ev["revenue"] else None,
            weeks=ev["weeks"],
            weeks_p90=ev["weeksP90"],
            effort=estimate,
            feasibility=ev["feasibility"],
            recommendation=ev["recommendation"],
            reason=ev["reason"],
            risks=ev["risks"],
            similar=[{"project": s["project"]["id"], "score": s["score"]} for s in ev["similar"]],
            confirmed=confirmed,
        )
        .returning(*evaluations.c)
    ).one()
    if log:
        events.log(
            conn,
            "agent",
            "idea.evaluated",
            f"Compared “{idea.title}” with {len(history)} past projects ({len(ev['similar'])} similar). "
            f"Drafted {len(idea.tickets)} tickets from Idea to Prod. "
            + (
                f"Effort model {estimate['model']}: {estimate['p50Weeks']:g} weeks likely, "
                f"up to {estimate['p90Weeks']:g}. "
                if estimate
                else ""
            )
            + f"Recommendation: {REC_WORD[ev['recommendation']]}.",
            subject_type="idea",
            subject_id=idea_id,
        )
    return _evaluation_out(row)


def set_assumption(
    conn: Connection, idea_id: str, position: int, confirmed: bool, by: str = "radar"
) -> IdeaOut:
    idea = get_idea(conn, idea_id)
    if idea.decision in ("go", "pass"):
        raise IdeaConflict(f"“{idea.title}” is already decided ({idea.decision}).")
    row = conn.execute(
        select(assumptions).where(assumptions.c.idea_id == idea_id, assumptions.c.position == position)
    ).first()
    if row is None:
        raise LookupError(f"No assumption {position} on idea {idea_id}")
    conn.execute(
        update(assumptions)
        .where(assumptions.c.id == row.id)
        .values(confirmed_at=func.now() if confirmed else None, confirmed_by=by if confirmed else None)
    )
    events.log(
        conn,
        "you",
        "assumption.confirmed" if confirmed else "assumption.reopened",
        f"{'Marked confirmed' if confirmed else 'Reopened'} ({row.owner_role}): {row.text}",
        via="radar",
        subject_type="idea",
        subject_id=idea_id,
    )
    return get_idea(conn, idea_id)


def decide(conn: Connection, idea_id: str, decision: str, by: str = "radar") -> tuple[IdeaOut, list[str]]:
    """Record a decision with the evaluation it was made against. Go publishes the drafted tickets."""
    idea = get_idea(conn, idea_id)
    if idea.decision in ("go", "pass"):
        raise IdeaConflict(f"“{idea.title}” is already decided ({idea.decision}).")
    ev = evaluate(conn, idea_id, log=False)
    conn.execute(
        insert(decisions).values(
            idea_id=idea_id,
            decision=decision,
            recommendation=ev.recommendation,
            evaluation_id=ev.id,
            decided_by=by,
        )
    )
    word = {"go": "Go", "validate": "Validate first", "pass": "Pass"}[decision]
    against = (
        f" (recommendation was {REC_WORD[ev.recommendation]})"
        if ev.recommendation not in (decision, "insufficient")
        else ""
    )
    events.log(
        conn,
        "you",
        f"idea.{decision}",
        f"Decision on “{idea.title}”: {word}{against}",
        via="radar",
        subject_type="idea",
        subject_id=idea_id,
    )

    published: list[str] = []
    if decision == "go":
        published = _publish(conn, idea)
        events.log(
            conn,
            "agent",
            "tickets.published",
            f"Published {len(published)} tickets for “{idea.title}” with implementation suggestions. "
            "No code was changed.",
            subject_type="idea",
            subject_id=idea_id,
        )
    elif decision == "validate":
        owners = " and ".join(dict.fromkeys(a.owner for a in idea.assumptions)) or "the owners"
        events.log(
            conn,
            "agent",
            "assumptions.requested",
            f"Asked {owners} to confirm {len(idea.assumptions)} assumption(s). Tickets stay as drafts.",
            subject_type="idea",
            subject_id=idea_id,
        )
    else:
        events.log(
            conn,
            "system",
            "idea.archived",
            "Idea archived with its evaluation, so it can be compared against future ideas.",
            subject_type="idea",
            subject_id=idea_id,
        )
    return get_idea(conn, idea_id), published


def _publish(conn: Connection, idea: IdeaOut) -> list[str]:
    """Turn the drafts into real tickets: the Idea ticket is done, the rest are to do."""
    ids = [t["id"] for t in idea.tickets]
    if conn.execute(select(tickets.c.id).where(tickets.c.id.in_(ids))).first():
        raise IdeaConflict("Some of this idea's ticket ids already exist.")
    project_id = conn.execute(
        select(projects.c.id).where(projects.c.name == idea.project)
    ).scalar_one_or_none()
    if project_id is None:
        order = conn.execute(select(func.coalesce(func.max(projects.c.sort_order) + 1, 0))).scalar_one()
        project_id = conn.execute(
            insert(projects).values(name=idea.project, sort_order=order).returning(projects.c.id)
        ).scalar_one()
    start = conn.execute(select(func.coalesce(func.max(tickets.c.sort_order) + 1, 0))).scalar_one()
    for i, t in enumerate(idea.tickets):
        conn.execute(
            insert(tickets).values(
                id=t["id"],
                project_id=project_id,
                area=t["area"],
                short=t["short"],
                title=t["title"],
                priority=t["priority"],
                status="done" if t["area"] == "Idea" else "todo",
                acceptance=t["acceptance"],
                suggestion=t["suggestion"],
                sort_order=start + i,
            )
        )
    for t in idea.tickets:
        for pos, dep in enumerate(t.get("after", [])):
            conn.execute(
                insert(ticket_dependencies).values(ticket_id=t["id"], depends_on_id=dep, position=pos)
            )
        pos = 0
        for use in t["uses"]:
            for col in use["columns"]:
                conn.execute(
                    insert(ticket_reads).values(
                        ticket_id=t["id"], source_id=use["source"], column_name=col, position=pos
                    )
                )
                pos += 1
    return ids
