"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-11-29 09:39:33.340879
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "airports",
        sa.Column("icao", sa.String(length=4), nullable=False),
        sa.Column("iata", sa.String(length=3), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("icao"),
    )
    op.create_table(
        "flights",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("callsign", sa.String(length=12), nullable=False),
        sa.Column("service_date", sa.Date(), nullable=False),
        sa.Column("airline_icao", sa.String(length=4), nullable=True),
        sa.Column("flight_number", sa.String(length=12), nullable=True),
        sa.Column("icao24", sa.String(length=8), nullable=True),
        sa.Column("origin_icao", sa.String(length=4), nullable=True),
        sa.Column("destination_icao", sa.String(length=4), nullable=True),
        sa.Column("route_source", sa.String(length=12), nullable=True),
        sa.Column("route_plausible", sa.Boolean(), nullable=True),
        sa.Column("fr24_id", sa.String(length=16), nullable=True),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("callsign", "service_date"),
    )
    op.create_table(
        "source_usage",
        sa.Column("source", sa.String(length=12), nullable=False),
        sa.Column("period_key", sa.String(length=10), nullable=False),
        sa.Column("unit", sa.String(length=10), nullable=False),
        sa.Column("used", sa.Float(), nullable=False),
        sa.Column("limit", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("source", "period_key"),
    )
    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("flight_id", sa.Integer(), nullable=False),
        sa.Column("callsign", sa.String(length=12), nullable=False),
        sa.Column("flight_number", sa.String(length=12), nullable=True),
        sa.Column("icao24", sa.String(length=8), nullable=True),
        sa.Column("origin_icao", sa.String(length=4), nullable=True),
        sa.Column("planned_destination_icao", sa.String(length=4), nullable=True),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("airport_icao", sa.String(length=4), nullable=True),
        sa.Column("basis", sa.String(length=12), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("landed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("landed_icao", sa.String(length=4), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closure", sa.String(length=32), nullable=True),
        sa.Column("last_data_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("history", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["flight_id"], ["flights.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("flight_id"),
    )
    op.create_index("ix_events_state", "events", ["state"], unique=False)
    op.create_table(
        "positions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("flight_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=12), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("on_ground", sa.Boolean(), nullable=False),
        sa.Column("altitude_ft", sa.Integer(), nullable=True),
        sa.Column("ground_speed_kt", sa.Integer(), nullable=True),
        sa.Column("heading_deg", sa.Integer(), nullable=True),
        sa.Column("vertical_rate_fpm", sa.Integer(), nullable=True),
        sa.Column("squawk", sa.String(length=4), nullable=True),
        sa.ForeignKeyConstraint(["flight_id"], ["flights.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("flight_id", "source", "observed_at"),
    )
    op.create_index(
        "ix_positions_flight_time", "positions", ["flight_id", "observed_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_positions_flight_time", table_name="positions")
    op.drop_table("positions")
    op.drop_index("ix_events_state", table_name="events")
    op.drop_table("events")
    op.drop_table("source_usage")
    op.drop_table("flights")
    op.drop_table("airports")
