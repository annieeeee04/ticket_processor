"""Ticket keys: the owning team's letters and a five-digit number, e.g. BE-10003.

Like Jira, each team has its own sequence, numbers are never reused, and a key says at a glance
which team a ticket belongs to. The same table is in src/data.ts (TEAM_KEY).
"""

import re
from collections.abc import Callable, Iterable

from sqlalchemy import Connection, select

from app.tables import ideas, tickets

TEAM_KEY = {
    "Idea": "PM",
    "Database": "DB",
    "Data platform": "DPLAT",
    "Data pipeline": "DATA",
    "Backend": "BE",
    "Frontend": "FE",
    "STG": "OPS",
    "QA": "QA",
    "Prod": "OPS",
}
FIRST_NUMBER = 10001
KEY = re.compile(r"^([A-Z]+)-(\d{5})$")


def highest(ids: Iterable[str]) -> dict[str, int]:
    """The highest number used so far for each team's letters."""
    top: dict[str, int] = {}
    for i in ids:
        if m := KEY.match(i):
            top[m[1]] = max(top.get(m[1], 0), int(m[2]))
    return top


def key_maker(conn: Connection) -> Callable[[str], str]:
    """Hands out the next free key for a ticket's area. Counts published tickets and every idea's
    draft tickets, so a draft never gets a key another ticket already has."""
    used = [r[0] for r in conn.execute(select(tickets.c.id))]
    for (drafts,) in conn.execute(select(ideas.c.drafts)):
        used += [t["id"] for t in drafts]
    top = highest(used)

    def next_key(area: str) -> str:
        team = TEAM_KEY[area]
        top[team] = max(top.get(team, 0) + 1, FIRST_NUMBER)
        return f"{team}-{top[team]:05d}"

    return next_key
