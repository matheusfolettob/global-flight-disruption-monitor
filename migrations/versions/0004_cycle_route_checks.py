"""cycles.route_checks: suspects whose route was checked, corrected or held (B11)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-29 14:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cycles", sa.Column("route_checks", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("cycles", "route_checks")
