"""crosscheck_runs and crosscheck_flights: daily check against FR24 (B15)

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-29 21:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "crosscheck_runs",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("airline", sa.String(length=8), nullable=False),
        sa.Column("ran_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("flights", sa.Integer(), nullable=False),
        sa.Column("diverted", sa.Integer(), nullable=False),
        sa.Column("returned", sa.Integer(), nullable=False),
        sa.Column("detected", sa.Integer(), nullable=False),
        sa.Column("late", sa.Integer(), nullable=False),
        sa.Column("missed", sa.Integer(), nullable=False),
        sa.Column("false_alarms", sa.Integer(), nullable=False),
        sa.Column("seen_flights", sa.Integer(), nullable=False),
        sa.Column("coverage_pct", sa.Float(), nullable=True),
        sa.Column("credits", sa.Integer(), nullable=True),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("error", sa.String(length=400), nullable=True),
        sa.PrimaryKeyConstraint("day", "airline"),
    )
    op.create_table(
        "crosscheck_flights",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("fr24_id", sa.String(length=16), nullable=False),
        sa.Column("airline", sa.String(length=8), nullable=False),
        sa.Column("callsign", sa.String(length=12), nullable=True),
        sa.Column("flight", sa.String(length=12), nullable=True),
        sa.Column("origin_icao", sa.String(length=4), nullable=True),
        sa.Column("planned_icao", sa.String(length=4), nullable=True),
        sa.Column("actual_icao", sa.String(length=4), nullable=True),
        sa.Column("takeoff_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("landed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("category", sa.String(length=12), nullable=False),
        sa.Column("outcome", sa.String(length=12), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=True),
        sa.Column("event_state", sa.String(length=12), nullable=True),
        sa.Column("event_airport", sa.String(length=4), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lead_minutes", sa.Float(), nullable=True),
        sa.Column("airport_right", sa.Boolean(), nullable=True),
        sa.Column("opensky_points", sa.Integer(), nullable=False),
        sa.Column("wingbits_points", sa.Integer(), nullable=False),
        sa.Column("coverage_pct", sa.Float(), nullable=True),
        sa.PrimaryKeyConstraint("day", "fr24_id"),
    )


def downgrade() -> None:
    op.drop_table("crosscheck_flights")
    op.drop_table("crosscheck_runs")
