"""collection method chosen from the dashboard, stored per cycle and per event

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-28 23:50:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "runtime_settings",
        sa.Column("key", sa.String(length=60), primary_key=True),
        sa.Column("value", sa.String(length=200), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.add_column("ingestion_runs", sa.Column("collection_method", sa.String(20), nullable=True))
    op.add_column("flight_events", sa.Column("collection_method", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("flight_events", "collection_method")
    op.drop_column("ingestion_runs", "collection_method")
    op.drop_table("runtime_settings")
