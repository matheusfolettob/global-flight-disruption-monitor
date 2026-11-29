"""aircraft and flight details on each snapshot (callsign, registration, type, squawk)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-29 01:10:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = (("callsign", 12), ("registration", 12), ("aircraft_type", 8), ("squawk", 4))


def upgrade() -> None:
    for name, size in COLUMNS:
        op.add_column("flight_snapshots", sa.Column(name, sa.String(size), nullable=True))


def downgrade() -> None:
    for name, _ in COLUMNS:
        op.drop_column("flight_snapshots", name)
