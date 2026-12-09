"""Settings per company: the email sender and the small admin settings
(app_settings) each belong to a company. Today's rows move to AbuAfsa.

email_settings: one row per company, keyed by the company (the old fixed
row id 1 goes). app_settings: keyed by (company, key). Both get PostgreSQL's
Row Level Security like every other company table (see 0026).

Revision ID: 0027
Revises: 0026
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | Sequence[str] | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_ID = "a0b0a75a-0000-4000-8000-000000000001"  # AbuAfsa
TABLES = ("app_settings", "email_settings")
POLICY = "relay_tenant"
CONDITION = (
    "coalesce(current_setting('relay.tenant_id', true), '') = '' "
    "OR tenant_id = nullif(current_setting('relay.tenant_id', true), '')::uuid"
)


def _postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _abuafsa() -> str:
    # SQLite keeps a Uuid as 32 hex digits without dashes.
    return f"'{TENANT_ID}'::uuid" if _postgres() else f"'{TENANT_ID.replace('-', '')}'"


def upgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("tenant_id", sa.Uuid(), nullable=True))
        op.execute(f"UPDATE {table} SET tenant_id = {_abuafsa()}")
    with op.batch_alter_table("app_settings") as batch:
        batch.alter_column("tenant_id", existing_type=sa.Uuid(), nullable=False)
        batch.drop_constraint("pk_app_settings", type_="primary")
        batch.create_primary_key("pk_app_settings", ["tenant_id", "key"])
        batch.create_index("ix_app_settings_tenant_id", ["tenant_id"])
        batch.create_foreign_key(
            "fk_app_settings_tenant_id_tenants",
            "tenants",
            ["tenant_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    with op.batch_alter_table("email_settings") as batch:
        batch.alter_column("tenant_id", existing_type=sa.Uuid(), nullable=False)
        batch.drop_constraint("pk_email_settings", type_="primary")
        batch.drop_column("id")
        batch.create_primary_key("pk_email_settings", ["tenant_id"])
        batch.create_index("ix_email_settings_tenant_id", ["tenant_id"])
        batch.create_foreign_key(
            "fk_email_settings_tenant_id_tenants",
            "tenants",
            ["tenant_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    if _postgres():
        for table in TABLES:
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            op.execute(
                f"CREATE POLICY {POLICY} ON {table} "
                f"USING ({CONDITION}) WITH CHECK ({CONDITION})"
            )


def downgrade() -> None:
    if _postgres():
        for table in TABLES:
            op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {table}")
            op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    # Only AbuAfsa's settings fit the old one-company tables.
    for table in TABLES:
        op.execute(f"DELETE FROM {table} WHERE tenant_id <> {_abuafsa()}")
    with op.batch_alter_table("email_settings") as batch:
        batch.drop_constraint("fk_email_settings_tenant_id_tenants", type_="foreignkey")
        batch.drop_index("ix_email_settings_tenant_id")
        batch.drop_constraint("pk_email_settings", type_="primary")
        batch.add_column(sa.Column("id", sa.Integer(), nullable=True))
    op.execute("UPDATE email_settings SET id = 1")
    with op.batch_alter_table("email_settings") as batch:
        batch.alter_column("id", existing_type=sa.Integer(), nullable=False)
        batch.create_primary_key("pk_email_settings", ["id"])
        batch.drop_column("tenant_id")
    with op.batch_alter_table("app_settings") as batch:
        batch.drop_constraint("fk_app_settings_tenant_id_tenants", type_="foreignkey")
        batch.drop_index("ix_app_settings_tenant_id")
        batch.drop_constraint("pk_app_settings", type_="primary")
        batch.create_primary_key("pk_app_settings", ["key"])
        batch.drop_column("tenant_id")
