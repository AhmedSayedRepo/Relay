"""Subscriptions: plans with limits, a company's plan and until when it is
paid, the payments the platform owner records by hand.

A company without a plan (AbuAfsa today) has no limits and never ends. With
a plan: it is "due" in the last 7 days, then has a 7-day grace ("grace", a
banner says when it stops), then is suspended on its own (reason
"subscription") until a payment is recorded, which resumes it.
"""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Uuid,
    func,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from relay.infrastructure.database import Base
from relay.infrastructure.tenancy import (
    BranchRow,
    MembershipRow,
    TenantRow,
    all_tenants,
)

WARN_DAYS = 7
GRACE_DAYS = 7
SUBSCRIPTION = "subscription"


class PlanRow(Base):
    __tablename__ = "plans"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # None: no limit.
    max_devices: Mapped[int | None] = mapped_column(Integer)
    max_branches: Mapped[int | None] = mapped_column(Integer)
    max_users: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class PaymentRow(Base):
    """A payment the platform owner recorded for a company (platform data:
    the company does not see this list)."""

    __tablename__ = "payments"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    created_by: Mapped[UUID | None] = mapped_column(Uuid)


def stops_on(company: TenantRow) -> date | None:
    """The day an unpaid company stops (after the grace)."""
    if not company.billing_active:
        return None  # no end date, no payments
    if company.plan_id is None or company.paid_until is None:
        return None
    return company.paid_until + timedelta(days=GRACE_DAYS)


def state(company: TenantRow, today: date) -> str:
    """none | active | due | grace | stopped."""
    if company.status != "ACTIVE" and company.suspended_reason == SUBSCRIPTION:
        return "stopped"
    end = stops_on(company)
    if end is None or company.paid_until is None:
        return "none"
    if today > company.paid_until:
        return "grace"
    if (company.paid_until - today).days < WARN_DAYS:
        return "due"
    return "active"


def add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


async def record_payment(
    session: AsyncSession,
    company: TenantRow,
    *,
    amount: Decimal,
    months: int,
    paid_on: date,
    note: str | None,
    by: UUID | None,
) -> date:
    """Record a payment and renew: from the day after the paid period (or the
    day it was paid, if that period ended). Resumes a company stopped for not
    renewing."""
    start = paid_on - timedelta(days=1)
    if company.paid_until is not None and company.paid_until > start:
        start = company.paid_until
    company.paid_until = add_months(start, months)
    if company.status != "ACTIVE" and company.suspended_reason == SUBSCRIPTION:
        company.status, company.suspended_reason = "ACTIVE", None
    session.add(
        PaymentRow(
            id=uuid4(),
            tenant_id=company.id,
            paid_on=paid_on,
            amount=amount,
            months=months,
            note=note,
            created_at=datetime.now(UTC),
            created_by=by,
        )
    )
    await session.flush()
    return company.paid_until


async def stop_unpaid(session: AsyncSession, today: date) -> list[UUID]:
    """Suspend the companies whose grace is over; returns them."""
    stopped = []
    for company in await session.scalars(
        select(TenantRow).where(
            TenantRow.status == "ACTIVE",
            TenantRow.billing_active.is_(True),
            TenantRow.plan_id.is_not(None),
            TenantRow.paid_until.is_not(None),
        )
    ):
        end = stops_on(company)
        if end is not None and today >= end:
            company.status, company.suspended_reason = "SUSPENDED", SUBSCRIPTION
            stopped.append(company.id)
    await session.commit()
    return stopped


async def usage(session: AsyncSession, company: UUID) -> dict[str, int]:
    from relay.infrastructure.models import DeviceRow, UserRow

    every = all_tenants()
    devices = await session.scalar(
        select(func.count())
        .select_from(DeviceRow)
        .where(
            DeviceRow.tenant_id == company,
            DeviceRow.status != "DISABLED",
            DeviceRow.deleted_at.is_(None),
        ),
        execution_options=every,
    )
    branches = await session.scalar(
        select(func.count())
        .select_from(BranchRow)
        .where(BranchRow.tenant_id == company, BranchRow.active.is_(True)),
        execution_options=every,
    )
    users = await session.scalar(
        select(func.count())
        .select_from(MembershipRow)
        .join(UserRow, UserRow.id == MembershipRow.user_id)
        .where(MembershipRow.tenant_id == company, UserRow.deleted_at.is_(None))
    )
    return {"devices": devices or 0, "branches": branches or 0, "users": users or 0}


class PlanLimitReached(Exception):
    def __init__(self, kind: str, most: int) -> None:
        super().__init__(f"Your plan allows {most} {kind}.")
        self.kind, self.most = kind, most


_WORD = {"devices": "phones", "branches": "branches", "users": "users"}


async def check_limit(session: AsyncSession, company: UUID | None, kind: str) -> None:
    """Refuse one more phone, branch or user past the company's plan. The
    company row stays locked until the caller commits, so two requests at
    once cannot both take the last place."""
    if company is None:
        return
    row = await session.get(TenantRow, company, with_for_update=True)
    plan = await session.get(PlanRow, row.plan_id) if row and row.plan_id else None
    most = getattr(plan, f"max_{kind}") if plan else None
    if most is None:
        return
    if (await usage(session, company))[kind] >= most:
        raise PlanLimitReached(_WORD[kind], most)


def plan_view(plan: PlanRow, companies: int = 0) -> dict[str, Any]:
    return {
        "id": str(plan.id),
        "name": plan.name,
        "price": float(plan.price),
        "max_devices": plan.max_devices,
        "max_branches": plan.max_branches,
        "max_users": plan.max_users,
        "companies": companies,
    }
