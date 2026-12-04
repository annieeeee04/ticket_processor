"""Who did it, and questions or fix proposals on alerts.

events.person names the signed-in person behind an action ("Lena Park (Data Platform)").
alerts.requests holds the conversation between the affected teams and the owner.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03 23:10:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("events", sa.Column("person", sa.Text(), nullable=True))
    op.add_column(
        "alerts",
        sa.Column("requests", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )


def downgrade() -> None:
    op.drop_column("alerts", "requests")
    op.drop_column("events", "person")
