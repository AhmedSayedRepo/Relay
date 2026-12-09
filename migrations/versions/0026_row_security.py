"""Row Level Security: PostgreSQL's own wall between companies.

On every company table, PostgreSQL hides and refuses the rows of companies
other than the transaction's (``relay.tenant_id``, told by the app); a
transaction without a company sees every row, as before. The app works as
the new role ``relay_app``, which cannot skip these rules (the owner, who
runs migrations and backups, still can). See relay.infrastructure.row_security.

PostgreSQL only; nothing to do on SQLite.

Revision ID: 0026
Revises: 0025
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026"
down_revision: str | Sequence[str] | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "relay_app"
POLICY = "relay_tenant"
# Frozen copy of row_security.TENANT_TABLES and CONDITION as of this revision.
TABLES = (
    "bank_account_branches",
    "bank_accounts",
    "binary_objects",
    "binary_upload_sessions",
    "branches",
    "configuration_deliveries",
    "device_configurations",
    "device_credentials",
    "device_installations",
    "devices",
    "enrollment_challenges",
    "ocr_results",
    "operator_audit",
    "processing_attempts",
    "processing_jobs",
    "raw_events",
    "receipt_candidates",
    "receipt_evidence",
    "receipt_exception_commands",
    "receipt_review_audit",
    "receipt_reviewed_fields",
    "receipt_sms_verifications",
    "shifts",
    "sms_verification_links",
    "training_capture_consents",
    "training_examples",
)
CONDITION = (
    "coalesce(current_setting('relay.tenant_id', true), '') = '' "
    "OR tenant_id = nullif(current_setting('relay.tenant_id', true), '')::uuid"
)


def _postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _postgres():
        return
    op.execute(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = "
        f"'{ROLE}') THEN CREATE ROLE {ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS; "
        "END IF; END $$"
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ROLE}")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
        f"TO {ROLE}"
    )
    op.execute(
        f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {ROLE}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {ROLE}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {ROLE}"
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {POLICY} ON {table} "
            f"USING ({CONDITION}) WITH CHECK ({CONDITION})"
        )


def downgrade() -> None:
    if not _postgres():
        return
    for table in TABLES:
        op.execute(f"DROP POLICY IF EXISTS {POLICY} ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {ROLE}"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
        f"REVOKE USAGE, SELECT, UPDATE ON SEQUENCES FROM {ROLE}"
    )
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {ROLE}")
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {ROLE}")
    op.execute(f"DROP ROLE IF EXISTS {ROLE}")
