"""Database schema for milestone 1: tables, tickets, dependencies and past projects.

Alembic migrations in backend/migrations are generated from this metadata. Ideas,
evaluations, alerts and the activity log arrive in later milestones (docs/BACKEND.md).
"""

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    MetaData,
    Table,
    Text,
    func,
)

AREAS = ("Idea", "Frontend", "Backend", "Database", "Data platform", "Data pipeline", "STG", "QA", "Prod")
SYSTEMS = ("Redshift", "MongoDB", "PostgreSQL", "Databricks", "Service")
PRIORITIES = ("major", "medium", "low")
STATUSES = ("todo", "in_progress", "done")
OUTCOMES = ("shipped", "cancelled")

metadata = MetaData(
    naming_convention={
        "pk": "pk_%(table_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "ix": "ix_%(table_name)s_%(column_0_name)s",
    }
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _created() -> Column:
    return Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now())


sources = Table(
    "sources",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),  # as code refers to it, e.g. public.orders
    Column("system", Text, nullable=False),
    Column("owner_team", Text, nullable=False),
    Column("migrating_to", Text),  # an announced migration, if any
    Column("last_updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("sort_order", Integer, nullable=False),
    _created(),
    CheckConstraint(_in("system", SYSTEMS), name="system"),
    CheckConstraint(f"migrating_to IS NULL OR {_in('migrating_to', SYSTEMS)}", name="migrating_to"),
)

source_columns = Table(
    "source_columns",
    metadata,
    Column("source_id", Text, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
    Column("name", Text, primary_key=True),  # for a service: an endpoint, e.g. POST /send
    Column("position", Integer, nullable=False),
)

projects = Table(
    "projects",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    Column("sort_order", Integer, nullable=False),
    _created(),
)

tickets = Table(
    "tickets",
    metadata,
    Column("id", Text, primary_key=True),  # Jira-style key, e.g. RR-2
    Column("project_id", Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("area", Text, nullable=False),
    Column("short", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("priority", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("acceptance", Text, nullable=False),
    Column("suggestion", Text, nullable=False),
    Column("sort_order", Integer, nullable=False),
    _created(),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(_in("area", AREAS), name="area"),
    CheckConstraint(_in("priority", PRIORITIES), name="priority"),
    CheckConstraint(_in("status", STATUSES), name="status"),
)

# "After" edges: ticket_id can start only when depends_on_id has landed.
ticket_dependencies = Table(
    "ticket_dependencies",
    metadata,
    Column("ticket_id", Text, ForeignKey("tickets.id", ondelete="CASCADE"), primary_key=True),
    Column("depends_on_id", Text, ForeignKey("tickets.id", ondelete="CASCADE"), primary_key=True),
    Column("position", Integer, nullable=False),
    CheckConstraint("ticket_id <> depends_on_id", name="not_self"),
)

# Column-level reads the watcher traces. column_name deliberately has no foreign key to
# source_columns: when an upstream team drops or renames a column, the read must survive
# so the watcher can report which tickets broke.
ticket_reads = Table(
    "ticket_reads",
    metadata,
    Column("ticket_id", Text, ForeignKey("tickets.id", ondelete="CASCADE"), primary_key=True),
    Column("source_id", Text, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True),
    Column("column_name", Text, primary_key=True),
    Column("position", Integer, nullable=False),
)

# Finished projects with attributed revenue: what the estimate learns from.
past_projects = Table(
    "past_projects",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("tags", ARRAY(Text), nullable=False),
    Column("annual_revenue_usd", Integer, nullable=False),
    Column("weeks", Integer, nullable=False),
    Column("outcome", Text, nullable=False),
    _created(),
    CheckConstraint(_in("outcome", OUTCOMES), name="outcome"),
    CheckConstraint("annual_revenue_usd >= 0 AND weeks > 0", name="positive"),
)
