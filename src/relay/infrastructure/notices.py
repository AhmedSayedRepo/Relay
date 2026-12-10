"""Messages from the platform owner to one company or to all, shown at the
top of every page of that company's portal until switched off."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Uuid, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from relay.infrastructure.database import Base

LEVELS = ("info", "warning", "urgent")


class NoticeRow(Base):
    __tablename__ = "platform_notices"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    # None: every company.
    tenant_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True
    )
    text: Mapped[str] = mapped_column(String(500), nullable=False)
    level: Mapped[str] = mapped_column(String(10), nullable=False, default="info")
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_by: Mapped[UUID | None] = mapped_column(Uuid)


def view(row: NoticeRow, company_name: str | None = None) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "company_id": str(row.tenant_id) if row.tenant_id else None,
        "company_name": company_name,
        "text": row.text,
        "level": row.level,
        "active": row.active,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


async def for_company(session: AsyncSession, company: UUID | None) -> list[NoticeRow]:
    """The switched-on messages a company sees, newest first."""
    if company is None:
        return []
    rows = await session.scalars(
        select(NoticeRow)
        .where(
            NoticeRow.active.is_(True),
            or_(NoticeRow.tenant_id.is_(None), NoticeRow.tenant_id == company),
        )
        .order_by(NoticeRow.created_at.desc())
        .limit(10)
    )
    return list(rows)
