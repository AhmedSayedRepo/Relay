"""A company's portal colours beside its main one: the accent (the side
menu's edges and marks) and the text colour on the main colour. None: as
before (the accent from the main colour, white text).

Revision ID: 0038
Revises: 0037
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: str | Sequence[str] | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "company_branding", sa.Column("accent", sa.String(length=7), nullable=True)
    )
    op.add_column(
        "company_branding",
        sa.Column("text_color", sa.String(length=7), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("company_branding", "text_color")
    op.drop_column("company_branding", "accent")
