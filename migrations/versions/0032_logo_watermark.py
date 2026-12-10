"""Whether a company's logo shows as a faint watermark on the portal's
pages (set by the platform owner). On by default, as it was.

Revision ID: 0032
Revises: 0031
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | Sequence[str] | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("company_branding") as batch:
        batch.add_column(
            sa.Column(
                "watermark", sa.Boolean(), nullable=False, server_default=sa.true()
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("company_branding") as batch:
        batch.drop_column("watermark")
