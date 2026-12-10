"""Messages from the platform owner to companies (platform_notices), and
each company's default portal language (Arabic, as before).

Revision ID: 0033
Revises: 0032
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | Sequence[str] | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tenants") as batch:
        batch.add_column(
            sa.Column(
                "default_language",
                sa.String(length=2),
                nullable=False,
                server_default="ar",
            )
        )
    op.create_table(
        "platform_notices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("text", sa.String(length=500), nullable=False),
        sa.Column("level", sa.String(length=10), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_platform_notices_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_notices")),
    )
    op.create_index(
        op.f("ix_platform_notices_tenant_id"), "platform_notices", ["tenant_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_platform_notices_tenant_id"), table_name="platform_notices")
    op.drop_table("platform_notices")
    with op.batch_alter_table("tenants") as batch:
        batch.drop_column("default_language")
