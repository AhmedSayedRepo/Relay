"""The company tables the platform owner manages across companies get the
same Row Level Security as every other company table (0026): a company's
session sees only its own branding, invites and payments. A notice with no
company is for every company, so each one sees it; only a session with no
company (the owner's pages, background work) writes one. The owner's pages
tell PostgreSQL no company (tenancy.across_companies).

Revision ID: 0035
Revises: 0034
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0035"
down_revision: str | Sequence[str] | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY = "relay_tenant"
CONDITION = (
    "coalesce(current_setting('relay.tenant_id', true), '') = '' "
    "OR tenant_id = nullif(current_setting('relay.tenant_id', true), '')::uuid"
)
TABLES = {
    "company_branding": CONDITION,
    "invites": CONDITION,
    "payments": CONDITION,
    "platform_notices": f"{CONDITION} OR tenant_id IS NULL",
}


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, using in TABLES.items():
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {POLICY} ON {table} "
            f"USING ({using}) WITH CHECK ({CONDITION})"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table in TABLES:
        op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
