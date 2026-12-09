"""How each company works: by shifts (as today) or by date, one day per
branch that closes by itself at a set time (see relay.infrastructure.
company_settings). Every company starts by shifts.

Revision ID: 0031
Revises: 0030
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | Sequence[str] | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tenants") as batch:
        batch.add_column(
            sa.Column(
                "period_mode",
                sa.String(length=8),
                nullable=False,
                server_default="shift",
            )
        )
        batch.add_column(sa.Column("day_ends_at", sa.String(length=5), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("tenants") as batch:
        batch.drop_column("day_ends_at")
        batch.drop_column("period_mode")
