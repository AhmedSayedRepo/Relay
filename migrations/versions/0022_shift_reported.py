"""What each closed shift's report said, to catch later changes.

A receipt can be confirmed after its shift closed (a late bank SMS, a
receipt brought back from Rejected). ``reported`` keeps the confirmed count
and money at close and every correction emailed since.

Revision ID: 0022
Revises: 0021
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0022"
down_revision: str | Sequence[str] | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    with op.batch_alter_table("shifts") as batch:
        batch.add_column(sa.Column("reported", json_type, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("shifts") as batch:
        batch.drop_column("reported")
