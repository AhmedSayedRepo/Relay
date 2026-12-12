"""The platform owner is the account flagged users.platform_admin, nothing
else. Until now an account was also the owner when its email matched the
owner's SHA-256, so an account made later with that email (by a company
admin, say, once the owner's own was gone) became the owner. The owner's
live account, made after 0028 ran, gets the flag here; from now on only the
operator's `create-admin` command, on the server, gives it to a new one.

Revision ID: 0036
Revises: 0035
"""

import hashlib
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036"
down_revision: str | Sequence[str] | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNER_EMAIL_SHA256 = "65af9b9913a360ffb2c8b9232468e2ea739e22dd788e958078fd867a3b7df44a"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "UPDATE users SET platform_admin = true WHERE deleted_at IS NULL AND "
            "encode(sha256(convert_to(lower(trim(email)), 'UTF8')), 'hex') = "
            f"'{OWNER_EMAIL_SHA256}'"
        )
        return
    rows = bind.execute(sa.text("SELECT id, email FROM users WHERE deleted_at IS NULL"))
    for user_id, email in rows.fetchall():
        digest = hashlib.sha256(str(email).strip().lower().encode()).hexdigest()
        if digest == OWNER_EMAIL_SHA256:
            bind.execute(
                sa.text("UPDATE users SET platform_admin = 1 WHERE id = :id"),
                {"id": user_id},
            )


def downgrade() -> None:
    """The flag stays: the email match it replaced comes back with the code."""
