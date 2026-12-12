from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    String,
    Uuid,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from relay.domain.devices import DeviceStatus
from relay.infrastructure.database import Base
from relay.infrastructure.tenancy import BranchScoped, TenantScoped


class UserRow(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'ADMIN'")
    )
    # Per-user grants/denials on top of the role defaults: {"page.users": true}.
    permissions: Mapped[dict[str, bool]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        server_default=text("'{}'"),
    )
    # Users with review history are kept (decisions point at them) but hidden.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The platform owner: manages the companies (infrastructure.platform).
    platform_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )


class RevokedSessionRow(Base):
    """A signed-out portal session: the cookie family (``sid``) is refused
    until every cookie it could have had expires, so a copy of the cookie
    taken before the sign-out does not keep working."""

    __tablename__ = "revoked_sessions"

    sid: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )


class BankAccountRow(TenantScoped, Base):
    """A company's bank account. Its bank SMS phones' messages confirm the
    receipts of every branch, or only of the branches listed for it."""

    __tablename__ = "bank_accounts"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    all_branches: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class BankAccountBranchRow(TenantScoped, Base):
    """A branch a bank account serves (when it is not for all branches)."""

    __tablename__ = "bank_account_branches"

    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("bank_accounts.id", ondelete="CASCADE"), primary_key=True
    )
    branch_id: Mapped[UUID] = mapped_column(
        ForeignKey("branches.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class DeviceRow(TenantScoped, BranchScoped, Base):
    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE', 'DISABLED', 'PENDING')", name="device_status"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    external_device_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    app_version: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[DeviceStatus] = mapped_column(
        Enum(
            DeviceStatus,
            name="device_status",
            native_enum=False,
            create_constraint=False,
            validate_strings=True,
        ),
        server_default=DeviceStatus.PENDING.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The phone's last health report and its last silence explained
    # (see phone_health); None for apps older than 0.8.1.
    health: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql")
    )
    # A deleted device that collected evidence is hidden, not erased.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # A bank SMS phone: the bank account its messages belong to.
    bank_account_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("bank_accounts.id", ondelete="SET NULL"), index=True
    )
    # A receipts phone: whether its receipts are money in (IN) or out (OUT).
    sms_direction: Mapped[str] = mapped_column(
        String(3), nullable=False, default="IN", server_default="IN"
    )
