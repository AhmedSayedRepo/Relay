"""Branches at work: every phone, shift and receipt belongs to a branch, and
the automatic shift close is set per branch.

Everything today goes to the company's one branch, "Main branch"; its
automatic close takes the time saved in Settings. Shift numbers now run on
per branch.

Revision ID: 0024
Revises: 0023
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | Sequence[str] | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BRANCH_ID = "a0b0a75a-0000-4000-8000-000000000002"

# Parents before children: a receipt's branch is its phone's.
TABLES = ("devices", "shifts", "receipt_candidates")


def _branch_literal() -> str:
    if op.get_bind().dialect.name == "postgresql":
        return f"'{BRANCH_ID}'::uuid"
    return f"'{BRANCH_ID.replace('-', '')}'"  # SQLite: 32 hex digits


def upgrade() -> None:
    with op.batch_alter_table("branches") as batch:
        batch.add_column(sa.Column("close_at", sa.String(length=5), nullable=True))
        batch.add_column(
            sa.Column(
                "close_on", sa.Boolean(), server_default=sa.false(), nullable=False
            )
        )
    # The automatic close saved in Settings becomes the main branch's.
    op.execute(
        "UPDATE branches SET close_at = (SELECT NULLIF(value, '') FROM app_settings "
        "WHERE key = 'shift_close_at')"
    )
    op.execute(
        "UPDATE branches SET close_on = (close_at IS NOT NULL AND COALESCE(("
        "SELECT value FROM app_settings WHERE key = 'shift_close_on'), '1') = '1')"
    )

    branch = _branch_literal()
    for table in TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("branch_id", sa.Uuid(), nullable=True))
        op.execute(f"UPDATE {table} SET branch_id = {branch}")
        with op.batch_alter_table(table) as batch:
            batch.alter_column("branch_id", existing_type=sa.Uuid(), nullable=False)
            batch.create_index(f"ix_{table}_branch_id", ["branch_id"])
            batch.create_foreign_key(
                f"fk_{table}_branch_id_branches",
                "branches",
                ["branch_id"],
                ["id"],
                ondelete="RESTRICT",
            )
    with op.batch_alter_table("shifts") as batch:
        batch.drop_constraint("uq_shifts_day_number", type_="unique")
        batch.create_unique_constraint(
            "uq_shifts_branch_day_number", ["branch_id", "day", "number"]
        )


def downgrade() -> None:
    with op.batch_alter_table("shifts") as batch:
        batch.drop_constraint("uq_shifts_branch_day_number", type_="unique")
        batch.create_unique_constraint("uq_shifts_day_number", ["day", "number"])
    for table in reversed(TABLES):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"fk_{table}_branch_id_branches", type_="foreignkey")
            batch.drop_index(f"ix_{table}_branch_id")
            batch.drop_column("branch_id")
    with op.batch_alter_table("branches") as batch:
        batch.drop_column("close_on")
        batch.drop_column("close_at")
