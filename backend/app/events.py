"""The activity log: who did what, when, and from where. Append-only (see migration 0003).

Reading it is filtered and paged on the server, so the page never holds the whole log:
newest first, a page at a time (keyset paging on id), optionally narrowed by keyword,
time range and actor.
"""

from datetime import datetime

from sqlalchemy import Connection, insert, or_, select

from app.schemas import EventOut
from app.tables import events


def log(
    conn: Connection,
    actor: str,
    kind: str,
    text: str,
    *,
    via: str | None = None,
    subject_type: str | None = None,
    subject_id: str | int | None = None,
    person: str | None = None,
) -> None:
    conn.execute(
        insert(events).values(
            actor=actor,
            kind=kind,
            text=text,
            via=via,
            subject_type=subject_type,
            subject_id=None if subject_id is None else str(subject_id),
            person=person,
        )
    )


PAGE = 50
MAX_PAGE = 200


def _like(term: str) -> str:
    """A case-insensitive "contains" pattern, with LIKE's wildcards in the term taken literally."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_events(
    conn: Connection,
    limit: int = PAGE,
    *,
    q: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    actor: str | None = None,
    before: int | None = None,
    after: int | None = None,
) -> list[EventOut]:
    """Newest first. `before` pages back (ids below it); `after` fetches only what is newer."""
    query = select(events).order_by(events.c.id.desc()).limit(min(max(limit, 1), MAX_PAGE))
    for word in (q or "").split():  # every word must appear, in the text, the kind or the person
        pattern = _like(word)
        query = query.where(
            or_(
                events.c.text.ilike(pattern, escape="\\"),
                events.c.kind.ilike(pattern, escape="\\"),
                events.c.person.ilike(pattern, escape="\\"),
            )
        )
    if since is not None:
        query = query.where(events.c.at >= since)
    if until is not None:
        query = query.where(events.c.at < until)
    if actor:
        query = query.where(events.c.actor == actor)
    if before is not None:
        query = query.where(events.c.id < before)
    if after is not None:
        query = query.where(events.c.id > after)
    rows = conn.execute(query)
    return [
        EventOut(
            id=r.id,
            at=r.at,
            actor=r.actor,
            via=r.via,
            kind=r.kind,
            text=r.text,
            subject_type=r.subject_type,
            subject_id=r.subject_id,
            person=r.person,
        )
        for r in rows
    ]
