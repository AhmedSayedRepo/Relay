"""Companies (tenants), branches and memberships; every business row belongs
to a company.

Today's data moves into the company AbuAfsa (أبو عفصه) and its one branch,
"Main branch"; every existing person becomes a member of it with their role.

Revision ID: 0023
Revises: 0022
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | Sequence[str] | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_ID = "a0b0a75a-0000-4000-8000-000000000001"
BRANCH_ID = "a0b0a75a-0000-4000-8000-000000000002"

# Every business table, parents before children.
TABLES = (
    "devices",
    "device_installations",
    "device_credentials",
    "enrollment_challenges",
    "device_configurations",
    "configuration_deliveries",
    "raw_events",
    "binary_objects",
    "binary_upload_sessions",
    "processing_jobs",
    "processing_attempts",
    "ocr_results",
    "receipt_candidates",
    "receipt_evidence",
    "receipt_exception_commands",
    "receipt_review_audit",
    "receipt_reviewed_fields",
    "receipt_sms_verifications",
    "sms_verification_links",
    "shifts",
    "operator_audit",
    "training_examples",
    "training_capture_consents",
)


def upgrade() -> None:
    tenants = op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("name_ar", sa.String(length=120), nullable=True),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenants")),
        sa.UniqueConstraint("slug", name=op.f("uq_tenants_slug")),
    )
    branches = op.create_table(
        "branches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("name_ar", sa.String(length=120), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_branches_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_branches")),
    )
    op.create_index(op.f("ix_branches_tenant_id"), "branches", ["tenant_id"])
    op.create_table(
        "memberships",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_memberships_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_memberships_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "tenant_id", name=op.f("pk_memberships")),
    )
    op.create_index(op.f("ix_memberships_tenant_id"), "memberships", ["tenant_id"])

    now = datetime.now(UTC)
    op.bulk_insert(
        tenants,
        [
            {
                "id": UUID(TENANT_ID),
                "name": "AbuAfsa",
                "name_ar": "أبو عفصه",
                "slug": "abuafsa",
                "status": "ACTIVE",
                "created_at": now,
            }
        ],
    )
    op.bulk_insert(
        branches,
        [
            {
                "id": UUID(BRANCH_ID),
                "tenant_id": UUID(TENANT_ID),
                "name": "Main branch",
                "name_ar": "الفرع الرئيسي",
                "timezone": "Africa/Cairo",
                "active": True,
                "created_at": now,
            }
        ],
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "INSERT INTO memberships (user_id, tenant_id, role, created_at) "
            f"SELECT id, '{TENANT_ID}'::uuid, role, created_at FROM users"
        )
    else:
        # SQLite keeps a Uuid as 32 hex digits without dashes.
        hex_id = TENANT_ID.replace("-", "")
        op.execute(
            "INSERT INTO memberships (user_id, tenant_id, role, created_at) "
            f"SELECT id, '{hex_id}', role, created_at FROM users"
        )

    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("tenant_id", sa.Uuid(), nullable=True))
        if bind.dialect.name == "postgresql":
            op.execute(f"UPDATE {table} SET tenant_id = '{TENANT_ID}'::uuid")
        else:
            op.execute(f"UPDATE {table} SET tenant_id = '{TENANT_ID.replace('-', '')}'")
        with op.batch_alter_table(table) as batch:
            batch.alter_column("tenant_id", existing_type=sa.Uuid(), nullable=False)
            batch.create_index(f"ix_{table}_tenant_id", ["tenant_id"])
            batch.create_foreign_key(
                f"fk_{table}_tenant_id_tenants",
                "tenants",
                ["tenant_id"],
                ["id"],
                ondelete="RESTRICT",
            )


def downgrade() -> None:
    for table in reversed(TABLES):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"fk_{table}_tenant_id_tenants", type_="foreignkey")
            batch.drop_index(f"ix_{table}_tenant_id")
            batch.drop_column("tenant_id")
    op.drop_index(op.f("ix_memberships_tenant_id"), table_name="memberships")
    op.drop_table("memberships")
    op.drop_index(op.f("ix_branches_tenant_id"), table_name="branches")
    op.drop_table("branches")
    op.drop_table("tenants")
