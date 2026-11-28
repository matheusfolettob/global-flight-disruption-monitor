"""origem do pouso real e motivo de encerramento sem pouso informado (D16)

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28 21:52:26.582310

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


CLOSURE_REASONS_OLD = "('post_landing_window_elapsed', 'dismissed')"
CLOSURE_REASONS_NEW = "('post_landing_window_elapsed', 'dismissed', 'no_landing_reported')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_flight_events_closure_reason"), "flight_events", type_="check")
    op.create_check_constraint(
        op.f("ck_flight_events_closure_reason"),
        "flight_events",
        f"closure_reason IN {CLOSURE_REASONS_NEW}",
    )
    op.add_column(
        "flight_events",
        sa.Column("actual_landing_source", sa.String(length=40), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_flight_events_actual_landing_source"),
        "flight_events",
        "actual_landing_source IN ('observed', 'inferred')",
    )
    # Eventos já existentes com pouso registrado vieram do provedor.
    op.execute(
        "UPDATE flight_events SET actual_landing_source = 'observed' "
        "WHERE actual_landing_airport_id IS NOT NULL"
    )
    op.create_check_constraint(
        op.f("ck_flight_events_landing_airport_has_source"),
        "flight_events",
        "(actual_landing_airport_id IS NULL) = (actual_landing_source IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_flight_events_landing_airport_has_source"), "flight_events", type_="check"
    )
    op.drop_constraint(
        op.f("ck_flight_events_actual_landing_source"), "flight_events", type_="check"
    )
    op.drop_column("flight_events", "actual_landing_source")
    op.execute(
        "UPDATE flight_events SET closure_reason = 'dismissed' "
        "WHERE closure_reason = 'no_landing_reported'"
    )
    op.drop_constraint(op.f("ck_flight_events_closure_reason"), "flight_events", type_="check")
    op.create_check_constraint(
        op.f("ck_flight_events_closure_reason"),
        "flight_events",
        f"closure_reason IN {CLOSURE_REASONS_OLD}",
    )
