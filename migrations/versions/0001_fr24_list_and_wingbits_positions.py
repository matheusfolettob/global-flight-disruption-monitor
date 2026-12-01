"""fr24 list and wingbits positions

Revision ID: 0001
Revises:
Create Date: 2026-12-01 07:30:25.780857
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
        "closure_days",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("airline", sa.String(length=8), nullable=False),
        sa.Column("ran_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("flights", sa.Integer(), nullable=False),
        sa.Column("settled_free", sa.Integer(), nullable=False),
        sa.Column("checked", sa.Integer(), nullable=False),
        sa.Column("unsettled", sa.Integer(), nullable=False),
        sa.Column("diverted", sa.Integer(), nullable=False),
        sa.Column("returned", sa.Integer(), nullable=False),
        sa.Column("detected", sa.Integer(), nullable=False),
        sa.Column("late", sa.Integer(), nullable=False),
        sa.Column("missed", sa.Integer(), nullable=False),
        sa.Column("false_alarms", sa.Integer(), nullable=False),
        sa.Column("coverage_pct", sa.Float(), nullable=True),
        sa.Column("credits", sa.Integer(), nullable=False),
        sa.Column("complete", sa.Boolean(), nullable=False),
        sa.Column("error", sa.String(length=400), nullable=True),
        sa.PrimaryKeyConstraint("day", "airline"),
    )
    op.create_table(
        "flights",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("fr24_id", sa.String(length=16), nullable=False),
        sa.Column("service_date", sa.Date(), nullable=False),
        sa.Column("airline_icao", sa.String(length=4), nullable=False),
        sa.Column("callsign", sa.String(length=12), nullable=True),
        sa.Column("flight_number", sa.String(length=12), nullable=True),
        sa.Column("registration", sa.String(length=12), nullable=True),
        sa.Column("icao24", sa.String(length=8), nullable=True),
        sa.Column("aircraft_type", sa.String(length=8), nullable=True),
        sa.Column("origin_icao", sa.String(length=4), nullable=True),
        sa.Column("destination_icao", sa.String(length=4), nullable=True),
        sa.Column("actual_destination_icao", sa.String(length=4), nullable=True),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("takeoff_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("landed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended", sa.Boolean(), nullable=False),
        sa.Column("listed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("arrived_icao", sa.String(length=4), nullable=True),
        sa.Column("arrived_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fr24_id"),
    )
    op.create_index("ix_flights_day", "flights", ["service_date"], unique=False)
    op.create_index("ix_flights_icao24", "flights", ["icao24"], unique=False)
    op.create_index(
        "ix_flights_registration", "flights", ["registration", "first_seen"], unique=False
    )
    op.create_table(
        "runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job", sa.String(length=12), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("stats", sa.JSON(), nullable=False),
        sa.Column("spent", sa.JSON(), nullable=False),
        sa.Column("errors", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_runs_job_time", "runs", ["job", "started_at"], unique=False)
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
        "closure_flights",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("flight_id", sa.Integer(), nullable=False),
        sa.Column("settled_by", sa.String(length=12), nullable=False),
        sa.Column("chain", sa.String(length=16), nullable=False),
        sa.Column("next_origin_icao", sa.String(length=4), nullable=True),
        sa.Column("actual_icao", sa.String(length=4), nullable=True),
        sa.Column("category", sa.String(length=10), nullable=False),
        sa.Column("outcome", sa.String(length=12), nullable=False),
        sa.Column("event_id", sa.Integer(), nullable=True),
        sa.Column("lead_minutes", sa.Float(), nullable=True),
        sa.Column("airport_right", sa.Boolean(), nullable=True),
        sa.Column("snapshots", sa.Integer(), nullable=False),
        sa.Column("seen", sa.Integer(), nullable=False),
        sa.Column("coverage_pct", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["flight_id"], ["flights.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("day", "flight_id"),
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
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=8), nullable=False),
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
        sa.ForeignKeyConstraint(["run_id"], ["runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("flight_id", "observed_at", "kind"),
    )
    op.create_index(
        "ix_positions_flight_time", "positions", ["flight_id", "observed_at"], unique=False
    )
    op.create_index("ix_positions_run", "positions", ["run_id"], unique=False)
    op.create_table(
        "watches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("flight_id", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=24), nullable=False),
        sa.Column("detail", sa.String(length=300), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_clue_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_reason", sa.String(length=24), nullable=True),
        sa.ForeignKeyConstraint(["flight_id"], ["flights.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_watches_open", "watches", ["ended_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_watches_open", table_name="watches")
    op.drop_table("watches")
    op.drop_index("ix_positions_run", table_name="positions")
    op.drop_index("ix_positions_flight_time", table_name="positions")
    op.drop_table("positions")
    op.drop_index("ix_events_state", table_name="events")
    op.drop_table("events")
    op.drop_table("closure_flights")
    op.drop_table("source_usage")
    op.drop_index("ix_runs_job_time", table_name="runs")
    op.drop_table("runs")
    op.drop_index("ix_flights_registration", table_name="flights")
    op.drop_index("ix_flights_icao24", table_name="flights")
    op.drop_index("ix_flights_day", table_name="flights")
    op.drop_table("flights")
    op.drop_table("closure_days")
    op.drop_table("airports")
