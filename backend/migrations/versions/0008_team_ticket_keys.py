"""Tickets now have team keys (BE-10003) instead of project keys (RR-2): reload the demo data.

The demo data is fictional, so instead of rewriting every key in place this empties the tables
that hold it; the next start (scripts/dev.py, or the release's migrate task) loads seed/demo.json
again, now with the new keys (and the generated ticket history, which seeding loads with it).
The activity log, Claude usage and the trained models are kept.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-03 21:50:00

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEMO_TABLES = (
    "decisions, evaluations, assumptions, ideas, alerts, catalog_snapshots, sim_actions, "
    "ticket_reads, ticket_dependencies, tickets, projects, source_columns, sources, past_projects, past_tickets"
)


def upgrade() -> None:
    op.execute(f"TRUNCATE {DEMO_TABLES} RESTART IDENTITY")


def downgrade() -> None:
    # Nothing to undo in the schema; reload the older seed by hand if ever needed.
    pass
