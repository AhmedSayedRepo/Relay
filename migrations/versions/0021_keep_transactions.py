"""Images expire on their own; their transactions stay much longer.

Until now a receipt's whole record (amount, reference, review, SMS match)
was deleted with its image after IMAGE_OBJECT_RETENTION_DAYS. From here the
image file alone goes then (image_delete_after); the record stays until
delete_after (TRANSACTION_RETENTION_DAYS, 730 days by default).

On PostgreSQL the records already stored get the longer date too, counted
from when they arrived, so nothing that is still here is lost.

Revision ID: 0021
Revises: 0020
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KEEP_DAYS = 730

# Rows that hang off a receipt image and expire with it.
BY_OBJECT = ("processing_jobs", "ocr_results", "receipt_candidates")
BY_JOB = ("processing_attempts",)
BY_CANDIDATE = (
    "receipt_review_audit",
    "receipt_reviewed_fields",
    "receipt_evidence",
    "receipt_exception_commands",
)


def upgrade() -> None:
    with op.batch_alter_table("binary_objects") as batch:
        batch.add_column(
            sa.Column("image_delete_after", sa.DateTime(timezone=True), nullable=True)
        )
        batch.add_column(
            sa.Column("image_deleted_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch.create_index(
            "ix_binary_objects_image_delete_after", ["image_delete_after"]
        )
    # The image keeps the date it had; the record gets the longer one.
    op.execute("UPDATE binary_objects SET image_delete_after = delete_after")
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(
        "UPDATE binary_objects SET delete_after = GREATEST(delete_after, "
        f"created_at + INTERVAL '{KEEP_DAYS} days')"
    )
    op.execute(
        "UPDATE raw_events e SET delete_after = o.delete_after "
        "FROM binary_objects o WHERE e.object_id = o.id"
    )
    for table in BY_OBJECT:
        op.execute(
            f"UPDATE {table} t SET expires_at = o.delete_after "
            "FROM binary_objects o WHERE t.object_id = o.id"
        )
    for table in BY_JOB:
        op.execute(
            f"UPDATE {table} t SET expires_at = j.expires_at "
            "FROM processing_jobs j WHERE t.job_id = j.id"
        )
    for table in BY_CANDIDATE:
        op.execute(
            f"UPDATE {table} t SET expires_at = c.expires_at "
            "FROM receipt_candidates c WHERE t.candidate_id = c.id"
        )


def downgrade() -> None:
    with op.batch_alter_table("binary_objects") as batch:
        batch.drop_index("ix_binary_objects_image_delete_after")
        batch.drop_column("image_deleted_at")
        batch.drop_column("image_delete_after")
