"""The activity log: who did what, when, and from where. Append-only (see migration 0003)."""

from sqlalchemy import Connection, insert, select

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
) -> None:
    conn.execute(
        insert(events).values(
            actor=actor,
            kind=kind,
            text=text,
            via=via,
            subject_type=subject_type,
            subject_id=None if subject_id is None else str(subject_id),
        )
    )


def list_events(conn: Connection, limit: int = 200) -> list[EventOut]:
    rows = conn.execute(select(events).order_by(events.c.id.desc()).limit(limit))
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
        )
        for r in rows
    ]
