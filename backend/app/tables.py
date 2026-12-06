"""Database schema.

Milestone 1: tables, tickets, dependencies and past projects.
Milestone 2: catalog snapshots, alerts and the simulated upstream changes.
Milestone 3: ideas, assumptions, evaluations, decisions and the activity log.
Milestone 4: Claude usage, metered against a monthly budget.
Milestone 5: finished-ticket history and the model registry.
Alembic migrations in backend/migrations are generated from this metadata (docs/BACKEND.md).
"""

from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    MetaData,
    Numeric,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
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
    Column("id", Text, primary_key=True),  # Jira-style key, e.g. BE-10001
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
    # Questions and fix proposals between the affected teams and the owner (app/alerting.py).
    Column("requests", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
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


# ── Milestone 3: ideas, decisions and the activity log ──────────────────────────

OWNER_ROLES = ("PM", "TPM", "Dev")
FEASIBILITY = ("High", "Medium", "Low")
RECOMMENDATIONS = ("go", "validate", "pass", "insufficient")
DECISIONS = ("go", "validate", "pass")
ACTORS = ("system", "agent", "you", "upstream")
IDEA_ORIGINS = ("seed", "radar")

# An idea and the tickets drafted for it (Idea → build → STG → QA → Prod). Drafts are a
# proposal: they become rows in `tickets` only when someone decides Go.
ideas = Table(
    "ideas",
    metadata,
    Column("id", Text, primary_key=True),
    Column("title", Text, nullable=False),
    Column("pitch", Text, nullable=False),
    Column("tags", ARRAY(Text), nullable=False),
    Column("project", Text, nullable=False),  # project name its tickets get when published
    Column("drafts", JSONB, nullable=False),  # TicketDraft[] in the frontend's shape
    Column("origin", Text, nullable=False),
    Column("sort_order", Integer, nullable=False),
    Column("drafted_model", Text),  # set when Claude drafted the tickets (milestone 4)
    Column("drafted_at", DateTime(timezone=True)),
    _created(),
    CheckConstraint(_in("origin", IDEA_ORIGINS), name="origin"),
)

assumptions = Table(
    "assumptions",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("idea_id", Text, ForeignKey("ideas.id", ondelete="CASCADE"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("text", Text, nullable=False),
    Column("owner_role", Text, nullable=False),
    Column("confirmed_at", DateTime(timezone=True)),
    Column("confirmed_by", Text),
    CheckConstraint(_in("owner_role", OWNER_ROLES), name="owner_role"),
    UniqueConstraint("idea_id", "position"),
)

# Every evaluation is kept, with the rules version that produced it, so an estimate made
# months ago can still be explained.
evaluations = Table(
    "evaluations",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("idea_id", Text, ForeignKey("ideas.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("model_version", Text, nullable=False),
    Column("revenue_low", Integer),
    Column("revenue_high", Integer),
    Column("weeks", Numeric(5, 1)),  # P50 when the effort model is used
    Column("weeks_p90", Numeric(5, 1)),
    Column("effort", JSONB),  # per-ticket P50/P90 days from the effort model
    Column("feasibility", Text, nullable=False),
    Column("recommendation", Text, nullable=False),
    Column("reason", Text, nullable=False),
    Column("risks", ARRAY(Text), nullable=False),
    Column("similar", JSONB, nullable=False),  # [{project, score}] the estimate came from
    Column("confirmed", ARRAY(Boolean), nullable=False),  # assumption state it was made with
    _created(),
    CheckConstraint(_in("feasibility", FEASIBILITY), name="feasibility"),
    CheckConstraint(_in("recommendation", RECOMMENDATIONS), name="recommendation"),
)

decisions = Table(
    "decisions",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("idea_id", Text, ForeignKey("ideas.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("decision", Text, nullable=False),
    Column("recommendation", Text, nullable=False),  # what the evaluation said at the time
    Column("evaluation_id", Integer, ForeignKey("evaluations.id", ondelete="SET NULL")),
    Column("decided_by", Text, nullable=False),
    Column("decided_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint(_in("decision", DECISIONS), name="decision"),
    CheckConstraint(_in("recommendation", RECOMMENDATIONS), name="recommendation"),
)

# The activity log. Append-only: a trigger (migration 0003) rejects UPDATE and DELETE, so
# nobody, the app included, can rewrite history. Reset (TRUNCATE) is the demo's only way out.
events = Table(
    "events",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column(
        "at", DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    ),  # time filter
    Column("actor", Text, nullable=False),
    Column("via", Text),
    Column("kind", Text, nullable=False),  # e.g. idea.submitted, alert.detected
    Column("text", Text, nullable=False),
    Column("subject_type", Text),
    Column("subject_id", Text),
    Column("person", Text),  # who, when a signed-in person did it, e.g. "Lena Park (Data Platform)"
    CheckConstraint(_in("actor", ACTORS), name="actor"),
    CheckConstraint(f"via IS NULL OR {_in('via', VIAS)}", name="via"),
)


# The agent's change runs (app/runs.py): steps planned from a playbook, then done one by one.
RUN_STATUSES = ("planned", "running", "done", "stopped")
change_runs = Table(
    "change_runs",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("alert_id", Integer, ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("created_by", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("status", Text, nullable=False),
    Column("steps", JSONB, nullable=False),  # [{n, kind, title, status, result?, ...}]
    CheckConstraint(_in("status", RUN_STATUSES), name="status"),
)

# Sign-in accounts (app/accounts.py): one per fictional employee, plus the admin. Not part of
# the demo reset, so changed passwords stay.
accounts = Table(
    "accounts",
    metadata,
    Column("id", Text, primary_key=True),  # the person's id in seed/people.json, or "admin"
    Column("username", Text, nullable=False, unique=True),
    Column("password_hash", Text, nullable=False),
    Column("is_admin", Boolean, nullable=False, server_default=text("false")),
    Column("failed_attempts", Integer, nullable=False, server_default=text("0")),
    Column("locked_until", DateTime(timezone=True)),
    Column("last_sign_in_at", DateTime(timezone=True)),
    Column("password_changed_at", DateTime(timezone=True)),
)

# Asking to change your username or password (app/accounts.py). The admin approves or rejects;
# only then does the change apply. A new password is kept only as its hash.
ACCOUNT_REQUEST_KINDS = ("username", "password")
ACCOUNT_REQUEST_STATUSES = ("pending", "approved", "rejected", "cancelled")
account_requests = Table(
    "account_requests",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("account_id", Text, ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("kind", Text, nullable=False),
    Column("new_username", Text),
    Column("password_hash", Text),
    Column("status", Text, nullable=False, server_default=text("'pending'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("decided_at", DateTime(timezone=True)),
    Column("decided_by", Text),
    Column("note", Text),
    CheckConstraint(_in("kind", ACCOUNT_REQUEST_KINDS), name="kind"),
    CheckConstraint(_in("status", ACCOUNT_REQUEST_STATUSES), name="status"),
)

# Open pages to push changes to (app/live.py): API Gateway WebSocket connection ids.
live_connections = Table(
    "live_connections",
    metadata,
    Column("id", Text, primary_key=True),
    Column("connected_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


# ── Milestone 4: Claude ─────────────────────────────────────────────────────────

# One row per Claude API call, so spend is visible and capped (CLAUDE_MONTHLY_BUDGET_USD).
# Never reset with the demo data (otherwise Reset would also reset the budget), which is
# also why idea_id is plain text rather than a foreign key.
llm_usage = Table(
    "llm_usage",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("at", DateTime(timezone=True), nullable=False, server_default=func.now(), index=True),
    Column("purpose", Text, nullable=False),  # e.g. draft_tickets
    Column("idea_id", Text),
    Column("model", Text, nullable=False),  # the model that answered (a fallback may differ)
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost_usd", Numeric(10, 5), nullable=False),
)

# ── Milestone 5: learning from finished tickets ─────────────────────────────────

past_tickets = Table(
    "past_tickets",
    metadata,
    Column("id", Text, primary_key=True),  # e.g. P-042-3
    Column("project", Text, nullable=False, index=True),  # held-out evaluation splits by project
    Column("area", Text, nullable=False),
    Column("priority", Text, nullable=False),
    Column("team", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("columns_read", Integer, nullable=False),
    Column("sources_read", Integer, nullable=False),
    Column("reads_migrating", Boolean, nullable=False),
    Column("after_count", Integer, nullable=False),
    Column("after_ids", ARRAY(Text), nullable=False),  # for project-level checks
    Column("finished_on", Date, nullable=False, index=True),  # for the time-based split
    Column("actual_days", Numeric(5, 1), nullable=False),
    CheckConstraint(_in("area", AREAS), name="area"),
    CheckConstraint(_in("priority", PRIORITIES), name="priority"),
    CheckConstraint("actual_days > 0", name="positive"),
)

# A small model registry. The effort model's trees are stored here as JSON (tens of kB), so the
# API needs no model file or ML library. Not cleared by demo reset: retraining is its own step.
model_versions = Table(
    "model_versions",
    metadata,
    Column("id", Integer, Identity(), primary_key=True),
    Column("name", Text, nullable=False),  # e.g. effort
    Column("version", Text, nullable=False),  # e.g. effort-gbr-20261201-1
    Column("trained_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("rows", Integer, nullable=False),  # training rows
    Column("metrics", JSONB, nullable=False),  # held-out results, model vs baseline
    Column("promoted", Boolean, nullable=False),  # beat the baseline, so it is used
    Column("model", JSONB, nullable=False),
    UniqueConstraint("version"),
)
