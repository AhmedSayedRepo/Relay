"""The platform: its owner, companies' sign-up requests, invites, and the
platform's own email sender (see relay.infrastructure.platform).

The platform owner is the account whose email has this SHA-256 (the email
itself is not written in this public repository).

Revision ID: 0028
Revises: 0027
"""

import hashlib
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | Sequence[str] | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER_EMAIL_SHA256 = "65af9b9913a360ffb2c8b9232468e2ea739e22dd788e958078fd867a3b7df44a"


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(
            sa.Column(
                "platform_admin",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # In SQL, so an offline (--sql) migration works too.
        op.execute(
            "UPDATE users SET platform_admin = true WHERE encode(sha256(convert_to("
            f"lower(trim(email)), 'UTF8')), 'hex') = '{OWNER_EMAIL_SHA256}'"
        )
    else:
        for user_id, email in bind.execute(sa.text("SELECT id, email FROM users")):
            digest = hashlib.sha256(str(email).strip().lower().encode()).hexdigest()
            if digest == OWNER_EMAIL_SHA256:
                bind.execute(
                    sa.text("UPDATE users SET platform_admin = 1 WHERE id = :id"),
                    {"id": user_id},
                )
    op.create_table(
        "signup_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_name", sa.String(length=120), nullable=False),
        sa.Column("contact_name", sa.String(length=120), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("branches", sa.Integer(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_signup_requests_tenant_id_tenants"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_signup_requests")),
    )
    op.create_index(op.f("ix_signup_requests_status"), "signup_requests", ["status"])
    op.create_table(
        "invites",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_invites_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invites")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_invites_token_hash")),
    )
    op.create_index(op.f("ix_invites_tenant_id"), "invites", ["tenant_id"])
    op.create_table(
        "platform_email",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sender_name", sa.String(length=120), nullable=False),
        sa.Column("sender_email", sa.String(length=254), nullable=False),
        sa.Column("password_encrypted", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_email")),
    )


def downgrade() -> None:
    op.drop_table("platform_email")
    op.drop_index(op.f("ix_invites_tenant_id"), table_name="invites")
    op.drop_table("invites")
    op.drop_index(op.f("ix_signup_requests_status"), table_name="signup_requests")
    op.drop_table("signup_requests")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("platform_admin")
