"""Bank accounts: a company's accounts, each for all branches or some, with
the bank SMS phones whose messages belong to it.

Every phone that receives bank SMS today (linked to a receipts phone, or
having sent one) becomes an account for all branches, named after the
phone, so receipts keep matching the same messages. A receipts phone's
"money in / money out" moves onto the phone.

Revision ID: 0025
Revises: 0024
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | Sequence[str] | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "bank_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "all_branches", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "active", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_bank_accounts_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_bank_accounts"),
    )
    op.create_index("ix_bank_accounts_tenant_id", "bank_accounts", ["tenant_id"])
    op.create_table(
        "bank_account_branches",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["bank_accounts.id"],
            name="fk_bank_account_branches_account_id_bank_accounts",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["branches.id"],
            name="fk_bank_account_branches_branch_id_branches",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name="fk_bank_account_branches_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "account_id", "branch_id", name="pk_bank_account_branches"
        ),
    )
    op.create_index(
        "ix_bank_account_branches_branch_id", "bank_account_branches", ["branch_id"]
    )
    op.create_index(
        "ix_bank_account_branches_tenant_id", "bank_account_branches", ["tenant_id"]
    )
    with op.batch_alter_table("devices") as batch:
        batch.add_column(sa.Column("bank_account_id", sa.Uuid(), nullable=True))
        batch.add_column(
            sa.Column(
                "sms_direction",
                sa.String(length=3),
                server_default="IN",
                nullable=False,
            )
        )
        batch.create_index("ix_devices_bank_account_id", ["bank_account_id"])
        batch.create_foreign_key(
            "fk_devices_bank_account_id_bank_accounts",
            "bank_accounts",
            ["bank_account_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Money in / out was kept on each receipts phone's links.
    op.execute(
        "UPDATE devices SET sms_direction = (SELECT l.direction FROM "
        "sms_verification_links l WHERE l.receipt_device_id = devices.id LIMIT 1) "
        "WHERE EXISTS (SELECT 1 FROM sms_verification_links l "
        "WHERE l.receipt_device_id = devices.id)"
    )
    # Each bank SMS phone becomes an account for all branches (same id).
    op.execute(
        "INSERT INTO bank_accounts (id, tenant_id, name, all_branches, active, "
        "created_at) SELECT d.id, d.tenant_id, d.name, TRUE, TRUE, CURRENT_TIMESTAMP "
        "FROM devices d WHERE d.deleted_at IS NULL AND (d.id IN "
        "(SELECT sms_device_id FROM sms_verification_links) OR d.id IN "
        "(SELECT device_id FROM raw_events WHERE collector = 'sms'))"
    )
    op.execute(
        "UPDATE devices SET bank_account_id = id "
        "WHERE id IN (SELECT id FROM bank_accounts)"
    )


def downgrade() -> None:
    with op.batch_alter_table("devices") as batch:
        batch.drop_constraint(
            "fk_devices_bank_account_id_bank_accounts", type_="foreignkey"
        )
        batch.drop_index("ix_devices_bank_account_id")
        batch.drop_column("sms_direction")
        batch.drop_column("bank_account_id")
    op.drop_index("ix_bank_account_branches_tenant_id", "bank_account_branches")
    op.drop_index("ix_bank_account_branches_branch_id", "bank_account_branches")
    op.drop_table("bank_account_branches")
    op.drop_index("ix_bank_accounts_tenant_id", "bank_accounts")
    op.drop_table("bank_accounts")
