"""estimated provider credits per cycle

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29 00:40:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ingestion_runs", sa.Column("credits_estimated", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("ingestion_runs", "credits_estimated")
