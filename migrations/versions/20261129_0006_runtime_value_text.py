"""runtime_settings.value as text: more than 5 airlines did not fit in 200 characters

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-29 01:35:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("runtime_settings", "value", type_=sa.Text(), existing_type=sa.String(200))


def downgrade() -> None:
    op.alter_column("runtime_settings", "value", type_=sa.String(200), existing_type=sa.Text())
