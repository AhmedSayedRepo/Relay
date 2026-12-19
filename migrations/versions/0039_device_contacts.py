"""Every phone contact with the server, kept 30 days: the connection log
behind the bank SMS page's popup and the phone_gap warning. A company table,
so it gets the same Row Level Security as the others (0026).

Revision ID: 0039
Revises: 0038
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0039"
down_revision: str | Sequence[str] | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("device_contacts",)
POLICY = "relay_tenant"
CONDITION = (
    "coalesce(current_setting('relay.tenant_id', true), '') = '' "
    "OR tenant_id = nullif(current_setting('relay.tenant_id', true), '')::uuid"
)


def upgrade() -> None:
    op.create_table(
        "device_contacts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("app_version", sa.String(length=64), nullable=True),
        sa.Column("report", sa.JSON(), nullable=True),
        sa.Column("delete_after", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('request', 'heartbeat')", name="contact_kind"),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name="fk_device_contacts_device_id_devices",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_device_contacts_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_device_contacts"),
    )
    op.create_index("ix_device_contacts_tenant_id", "device_contacts", ["tenant_id"])
    op.create_index(
        "ix_device_contacts_device_at", "device_contacts", ["device_id", "at"]
    )
    op.create_index(
        "ix_device_contacts_delete_after", "device_contacts", ["delete_after"]
    )
    if op.get_bind().dialect.name == "postgresql":
        for table in TABLES:
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY {POLICY} ON {table} "
                f"USING ({CONDITION}) WITH CHECK ({CONDITION})"
            )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in TABLES:
            op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {table}")
    op.drop_table("device_contacts")
