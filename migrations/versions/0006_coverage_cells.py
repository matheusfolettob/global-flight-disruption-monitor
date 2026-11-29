"""coverage grid: cells in scope, monitored flights per cell, OpenSky per cell and hour (B13)

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29 19:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cells",
        sa.Column("cell", sa.String(length=12), nullable=False),
        sa.Column("planned_routes", sa.Integer(), nullable=False),
        sa.Column("observed_per_day", sa.Float(), nullable=False),
        sa.Column("airports", sa.String(length=400), nullable=False),
        sa.Column("airlines", sa.String(length=80), nullable=False),
        sa.Column("reason", sa.String(length=12), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cell"),
    )
    op.create_table(
        "cell_flights",
        sa.Column("cell", sa.String(length=12), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("callsign", sa.String(length=12), nullable=False),
        sa.Column("opensky", sa.Boolean(), nullable=False),
        sa.Column("wingbits", sa.Boolean(), nullable=False),
        sa.Column("low", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("cell", "day", "callsign"),
    )
    op.create_table(
        "cell_hours",
        sa.Column("cell", sa.String(length=12), nullable=False),
        sa.Column("hour", sa.DateTime(timezone=True), nullable=False),
        sa.Column("opensky_all", sa.Integer(), nullable=False),
        sa.Column("opensky_low", sa.Integer(), nullable=False),
        sa.Column("lost", sa.Integer(), nullable=False),
        sa.Column("lost_low", sa.Integer(), nullable=False),
        sa.Column("found", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("cell", "hour"),
    )


def downgrade() -> None:
    op.drop_table("cell_hours")
    op.drop_table("cell_flights")
    op.drop_table("cells")
