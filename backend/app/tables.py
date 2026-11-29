"""Database schema.

Milestone 1: tables, tickets, dependencies and past projects.
Milestone 2: catalog snapshots, alerts and the simulated upstream changes.
Alembic migrations in backend/migrations are generated from this metadata. Ideas,
evaluations and the activity log arrive in later milestones (docs/BACKEND.md).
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
from sqlalchemy.dialects.postgresql import JSONB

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
    # When this row's schema or location last changed (demo: set by the simulated upstream
    # team), so an alert can say how long the change went unnoticed.
    Column("changed_at", DateTime(timezone=True)),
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


# ── Milestone 2: the watcher ────────────────────────────────────────────────────

CHANGE_KINDS = ("moved", "column_renamed", "column_dropped", "column_added", "stale")
ALERT_STATUSES = ("open", "held", "approved", "logged")
VIAS = ("radar", "slack")

# What the watcher saw last time, as the same JSON the API serves for sources. Each scan
# compares the live catalog with the newest snapshot and stores a new one only on change.
catalog_snapshots = Table(
    "catalog_snapshots",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("taken_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("catalog", JSONB, nullable=False),
)

# One row per detected change. Level 1 rows are only logged; levels 2 and 3 wait for a person.
alerts = Table(
    "alerts",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("source_id", Text, ForeignKey("sources.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", Text, nullable=False),
    Column("change", JSONB, nullable=False),  # the watcher's change record, as served to the frontend
    Column("level", Integer, nullable=False),
    Column("status", Text, nullable=False),
    Column("direct", ARRAY(Text), nullable=False),  # tickets that read the changed data
    Column("downstream", ARRAY(Text), nullable=False),  # tickets that come after them
    Column("fix", Text, nullable=False),
    Column("detected_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("latency_sec", Integer),  # time from the change to its detection, when known
    Column("resolved_at", DateTime(timezone=True)),
    Column("resolved_by", Text),
    Column("resolved_via", Text),
    CheckConstraint(_in("kind", CHANGE_KINDS), name="kind"),
    CheckConstraint("level BETWEEN 1 AND 3", name="level"),
    CheckConstraint(_in("status", ALERT_STATUSES), name="status"),
    CheckConstraint(f"resolved_via IS NULL OR {_in('resolved_via', VIAS)}", name="resolved_via"),
)

# Demo only: which simulated upstream changes (seed/upstream.json) have been made.
sim_actions = Table(
    "sim_actions",
    metadata,
    Column("action_id", Text, primary_key=True),
    Column("source_id", Text, ForeignKey("sources.id", ondelete="CASCADE"), nullable=False),
    Column("applied_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
