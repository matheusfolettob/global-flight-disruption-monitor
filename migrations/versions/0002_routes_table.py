"""routes table

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-29 09:56:06.858959
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "routes",
        sa.Column("callsign", sa.String(length=12), nullable=False),
        sa.Column("airline_icao", sa.String(length=4), nullable=True),
        sa.Column("number", sa.String(length=12), nullable=True),
        sa.Column("airport_codes", sa.String(length=80), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("callsign"),
    )


def downgrade() -> None:
    op.drop_table("routes")
