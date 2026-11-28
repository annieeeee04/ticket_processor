from collections import defaultdict

from sqlalchemy import Connection, func, select

from app.schemas import PastProjectOut, SourceOut, TicketOut, UseOut
from app.tables import (
    past_projects,
    projects,
    source_columns,
    sources,
    ticket_dependencies,
    ticket_reads,
    tickets,
)


def fetch_sources(conn: Connection) -> list[SourceOut]:
    now = conn.execute(select(func.now())).scalar_one()
    columns: dict[str, list[str]] = defaultdict(list)
    for row in conn.execute(
        select(source_columns).order_by(source_columns.c.source_id, source_columns.c.position)
    ):
        columns[row.source_id].append(row.name)
    return [
        SourceOut(
            id=row.id,
            name=row.name,
            system=row.system,
            owner=row.owner_team,
            columns=columns[row.id],
            last_updated_days_ago=max(0, (now - row.last_updated_at).days),
            migrating_to=row.migrating_to,
        )
        for row in conn.execute(select(sources).order_by(sources.c.sort_order))
    ]


def fetch_tickets(conn: Connection, ticket_id: str | None = None) -> list[TicketOut]:
    query = (
        select(tickets, projects.c.name.label("project_name"))
        .join(projects, projects.c.id == tickets.c.project_id)
        .order_by(projects.c.sort_order, tickets.c.sort_order)
    )
    reads_q = select(ticket_reads).order_by(ticket_reads.c.ticket_id, ticket_reads.c.position)
    deps_q = select(ticket_dependencies).order_by(
        ticket_dependencies.c.ticket_id, ticket_dependencies.c.position
    )
    if ticket_id is not None:
        query = query.where(tickets.c.id == ticket_id)
        reads_q = reads_q.where(ticket_reads.c.ticket_id == ticket_id)
        deps_q = deps_q.where(ticket_dependencies.c.ticket_id == ticket_id)

    # Reads keep their order: grouped by source in first-seen order, columns in position order.
    uses: dict[str, dict[str, list[str]]] = defaultdict(dict)
    for row in conn.execute(reads_q):
        uses[row.ticket_id].setdefault(row.source_id, []).append(row.column_name)
    after: dict[str, list[str]] = defaultdict(list)
    for row in conn.execute(deps_q):
        after[row.ticket_id].append(row.depends_on_id)

    return [
        TicketOut(
            id=row.id,
            project=row.project_name,
            area=row.area,
            short=row.short,
            title=row.title,
            priority=row.priority,
            status=row.status,
            uses=[UseOut(source=s, columns=c) for s, c in uses[row.id].items()],
            after=after[row.id] or None,
            acceptance=row.acceptance,
            suggestion=row.suggestion,
        )
        for row in conn.execute(query)
    ]


def fetch_history(conn: Connection) -> list[PastProjectOut]:
    return [
        PastProjectOut(
            id=row.id,
            name=row.name,
            tags=list(row.tags),
            annual_revenue=row.annual_revenue_usd,
            weeks=row.weeks,
            outcome=row.outcome,
        )
        for row in conn.execute(select(past_projects).order_by(past_projects.c.id))
    ]
