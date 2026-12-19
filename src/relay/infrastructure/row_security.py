"""PostgreSQL Row Level Security: the database's own wall between companies.

The ORM already adds ``tenant_id = <current>`` to every query (tenancy). This
is the second wall, for anything that slips past it (a raw SQL query, a Core
statement): on every company table, PostgreSQL itself hides and refuses the
rows of other companies.

- The app connects as the database owner but works as ``relay_app``
  (``SET ROLE`` on each new connection), a role without the owner's right to
  skip these rules. Migrations and backups keep the owner's rights.
- Each transaction tells PostgreSQL its company (``relay.tenant_id``, set by
  tenancy). A transaction without a company (a background job working for
  all of them, a phone signing in before its company is known) sees every
  row, as before; one with a company sees and writes only that company's.

Migrations 0026 and 0027 install it; tests install the same on their own
schema.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

APP_ROLE = "relay_app"
POLICY = "relay_tenant"
SETTING = "relay.tenant_id"

# Every table with a tenant_id (tenancy.TenantScoped): migration 0026, then
# 0027 (the settings). A new company table needs its own migration adding the
# same policy.
TENANT_TABLES = (
    "app_settings",
    "bank_account_branches",
    "bank_accounts",
    "binary_objects",
    "binary_upload_sessions",
    "branches",
    "configuration_deliveries",
    "device_configurations",
    "device_contacts",
    "device_credentials",
    "device_installations",
    "devices",
    "email_settings",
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

# Company rows that are not TenantScoped (the platform owner's pages read
# them across companies): the same wall since migration 0035.
OWNER_TABLES = ("company_branding", "invites", "payments")
# Notices: one with no company is for every company.
NOTICES = "platform_notices"

# No company set (or set to ''): every row; else only that company's rows.
# nullif keeps '' from ever being cast to uuid.
CONDITION = (
    f"coalesce(current_setting('{SETTING}', true), '') = '' "
    f"OR tenant_id = nullif(current_setting('{SETTING}', true), '')::uuid"
)

# A notice for every company (no company) is seen by each; only an owner
# session (no company) writes one.
SHARED_CONDITION = f"{CONDITION} OR tenant_id IS NULL"

_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")


def _name(value: str) -> str:
    if not _NAME.match(value):
        raise ValueError(f"not a plain SQL name: {value!r}")
    return value


def setup_statements(role: str = APP_ROLE, schema: str = "public") -> list[str]:
    """The role, its rights, and the policy on every company table."""
    role, schema = _name(role), _name(schema)
    statements = [
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') "
        f"THEN CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS; END IF; END $$",
        f"GRANT USAGE ON SCHEMA {schema} TO {role}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {schema} "
        f"TO {role}",
        f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA {schema} TO {role}",
        # Tables later migrations create get the same rights.
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} "
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} "
        f"GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {role}",
    ]
    for table in TENANT_TABLES:
        statements += policy_statements(table, schema)
    return statements + later_statements(schema)


def policy_statements(
    table: str, schema: str = "public", using: str = CONDITION
) -> list[str]:
    table, schema = _name(table), _name(schema)
    return [
        f"ALTER TABLE {schema}.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE {schema}.{table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY {POLICY} ON {schema}.{table} "
        f"USING ({using}) WITH CHECK ({CONDITION})",
    ]


def later_statements(schema: str = "public") -> list[str]:
    """Migration 0035: the wall on the owner-managed company tables."""
    statements: list[str] = []
    for table in OWNER_TABLES:
        statements += policy_statements(table, schema)
    return statements + policy_statements(NOTICES, schema, SHARED_CONDITION)


def later_teardown(schema: str = "public") -> list[str]:
    schema = _name(schema)
    statements: list[str] = []
    for table in (*OWNER_TABLES, NOTICES):
        statements += [
            f"DROP POLICY IF EXISTS {POLICY} ON {schema}.{table}",
            f"ALTER TABLE {schema}.{table} NO FORCE ROW LEVEL SECURITY",
            f"ALTER TABLE {schema}.{table} DISABLE ROW LEVEL SECURITY",
        ]
    return statements


def teardown_statements(role: str = APP_ROLE, schema: str = "public") -> list[str]:
    """Undo setup_statements; the role stays (it may serve other schemas)."""
    role, schema = _name(role), _name(schema)
    statements = later_teardown(schema)
    for table in TENANT_TABLES:
        statements += [
            f"DROP POLICY IF EXISTS {POLICY} ON {schema}.{table}",
            f"ALTER TABLE {schema}.{table} NO FORCE ROW LEVEL SECURITY",
            f"ALTER TABLE {schema}.{table} DISABLE ROW LEVEL SECURITY",
        ]
    return statements + [
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} "
        f"REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {role}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} "
        f"REVOKE USAGE, SELECT, UPDATE ON SEQUENCES FROM {role}",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA {schema} FROM {role}",
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA {schema} FROM {role}",
        f"REVOKE USAGE ON SCHEMA {schema} FROM {role}",
    ]


def use_role(engine: AsyncEngine, role: str) -> None:
    """Each new connection works as ``role`` when that role exists (after
    migration 0026); before it, or if the switch is refused, it keeps the
    connecting user's rights, as before."""
    role = _name(role)

    @event.listens_for(engine.sync_engine, "connect")
    def _switch(dbapi_connection: Any, _record: Any) -> None:
        async def switch(connection: Any) -> None:
            # Outside a transaction on purpose: a rollback must not undo it.
            try:
                if await connection.fetchval(
                    "SELECT 1 FROM pg_roles WHERE rolname = $1", role
                ):
                    await connection.execute(f"SET ROLE {role}")
            except Exception:  # noqa: BLE001 - keep working without the wall
                logger.warning("row security: could not switch to %s", role)

        dbapi_connection.run_async(switch)
