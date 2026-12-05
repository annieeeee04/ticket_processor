"""Load the fictional demo data (seed/demo.json) into Postgres.

    uv run python -m app.seed            # only into empty tables
    uv run python -m app.seed --reset    # wipe these tables first

The same file is the frontend's offline fallback, so the API and the sample never drift.
"""

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, func, insert, select, text

from app import events
from app.accounts import ensure_accounts
from app.alerting import take_snapshot
from app.config import SEED_DIR
from app.db import get_engine
from app.ideas import seed_ideas
from app.tables import (
    past_projects,
    past_tickets,
    projects,
    source_columns,
    sources,
    ticket_dependencies,
    ticket_reads,
    tickets,
)
from app.ticket_history import generate as generate_ticket_history

SEED_FILE = SEED_DIR / "demo.json"
SEEDED_TABLES = (
    "events, decisions, evaluations, assumptions, ideas, change_runs, "
    "alerts, catalog_snapshots, sim_actions, "
    "ticket_reads, ticket_dependencies, tickets, projects, source_columns, sources, past_projects, past_tickets"
)


class SeedRefused(Exception):
    pass


def load_seed(path: Path = SEED_FILE) -> dict[str, Any]:
    return json.loads(path.read_text())


def seed_ticket_history(conn: Connection) -> int:
    """Finished tickets the effort model learns from (fictional, generated deterministically)."""
    finished = generate_ticket_history()
    conn.execute(
        insert(past_tickets),
        [
            {
                "id": t["id"],
                "project": t["project"],
                "area": t["area"],
                "priority": t["priority"],
                "team": t["team"],
                "title": t["title"],
                "columns_read": t["columnsRead"],
                "sources_read": t["sourcesRead"],
                "reads_migrating": t["readsMigrating"],
                "after_count": t["after"],
                "after_ids": t["afterIds"],
                "finished_on": t["finishedOn"],
                "actual_days": t["actualDays"],
            }
            for t in finished
        ],
    )
    return len(finished)


def seed(conn: Connection, data: dict[str, Any], reset: bool = False) -> dict[str, int]:
    if reset:
        conn.execute(text(f"TRUNCATE {SEEDED_TABLES} RESTART IDENTITY"))
    elif conn.execute(select(func.count()).select_from(tickets)).scalar_one():
        raise SeedRefused("Tables already hold data. Run with --reset to replace them.")

    now = conn.execute(select(func.now())).scalar_one()
    for i, s in enumerate(data["sources"]):
        conn.execute(
            insert(sources).values(
                id=s["id"],
                name=s["name"],
                system=s["system"],
                owner_team=s["owner"],
                migrating_to=s.get("migratingTo"),
                last_updated_at=now - timedelta(days=s["lastUpdatedDaysAgo"]),
                sort_order=i,
            )
        )
        for pos, col in enumerate(s["columns"]):
            conn.execute(insert(source_columns).values(source_id=s["id"], name=col, position=pos))

    project_ids: dict[str, int] = {}
    for t in data["tickets"]:
        if t["project"] not in project_ids:
            project_ids[t["project"]] = conn.execute(
                insert(projects)
                .values(name=t["project"], sort_order=len(project_ids))
                .returning(projects.c.id)
            ).scalar_one()

    for i, t in enumerate(data["tickets"]):
        conn.execute(
            insert(tickets).values(
                id=t["id"],
                project_id=project_ids[t["project"]],
                area=t["area"],
                short=t["short"],
                title=t["title"],
                priority=t["priority"],
                status=t["status"],
                acceptance=t["acceptance"],
                suggestion=t["suggestion"],
                sort_order=i,
            )
        )
    # Edges after every ticket exists, so order in the file doesn't matter.
    for t in data["tickets"]:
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

    for p in data["history"]:
        conn.execute(
            insert(past_projects).values(
                id=p["id"],
                name=p["name"],
                tags=p["tags"],
                annual_revenue_usd=p["annualRevenue"],
                weeks=p["weeks"],
                outcome=p["outcome"],
            )
        )

    finished = seed_ticket_history(conn)

    # The watcher's baseline: its first scan compares against this catalog.
    take_snapshot(conn)
    idea_count = seed_ideas(conn)
    ensure_accounts(conn)  # only adds missing accounts; passwords people changed stay
    events.log(
        conn,
        "system",
        "demo.loaded",
        f"Demo data loaded: {len(data['sources'])} tables and services, {len(data['tickets'])} tickets, "
        f"{idea_count} ideas. The watcher scans every table against its last snapshot.",
    )

    return {
        "sources": len(data["sources"]),
        "tickets": len(data["tickets"]),
        "past_projects": len(data["history"]),
        "past_tickets": finished,
        "ideas": idea_count,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--reset", action="store_true", help="wipe the seeded tables before loading")
    args = parser.parse_args()
    try:
        with get_engine().begin() as conn:
            counts = seed(conn, load_seed(), reset=args.reset)
    except SeedRefused as err:
        print(err, file=sys.stderr)
        return 1
    print("Seeded:", ", ".join(f"{n} {k}" for k, n in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
