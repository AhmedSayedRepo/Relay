"""The platform: the companies using Relay, their sign-up requests, the
invites their people get, and the platform's own email sender.

Only the platform owner (``users.platform_admin``) manages it. The platform
sees numbers per company, never a company's receipts. These tables are not a
company's data (no tenant wall): a sign-up request has no company yet, and an
invite is opened before anyone has signed in.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    Uuid,
    func,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from relay.application.account_recovery_ports import OutgoingEmail
from relay.infrastructure.config import Settings
from relay.infrastructure.database import Base
from relay.infrastructure.email_settings import GMAIL_HOST, GMAIL_SSL_PORT, decrypt
from relay.infrastructure.mailer import MailConfig
from relay.infrastructure.tenancy import (
    DEFAULT_BRANCH_NAME,
    DEFAULT_BRANCH_NAME_AR,
    BranchRow,
    MembershipRow,
    TenantRow,
    all_tenants,
    bind_company,
)

# The platform owner's email, as SHA-256 (the address is not written in this
# public repository). Only the operator's `create-admin` command on the
# server uses it, to flag the owner's account when it makes it (migrations
# 0028 and 0036 flagged the existing one).
OWNER_EMAIL_SHA256 = "65af9b9913a360ffb2c8b9232468e2ea739e22dd788e958078fd867a3b7df44a"

INVITE_DAYS = 7
PENDING, APPROVED, REJECTED = "PENDING", "APPROVED", "REJECTED"
PLATFORM_EMAIL_ID = 1


class SignupRequestRow(Base):
    """A company asking to use Relay, waiting for the platform owner."""

    __tablename__ = "signup_requests"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    company_name: Mapped[str] = mapped_column(String(120), nullable=False)
    contact_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    branches: Mapped[int] = mapped_column(Integer, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[UUID | None] = mapped_column(Uuid)
    tenant_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="SET NULL")
    )


class InviteRow(Base):
    """A link to create an account in (or join) a company, sent by email.
    Only the token's hash is kept."""

    __tablename__ = "invites"

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None] = mapped_column(Uuid)


class PlatformEmailRow(Base):
    """The Gmail the platform's own emails (invites) are sent from."""

    __tablename__ = "platform_email"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sender_name: Mapped[str] = mapped_column(String(120), nullable=False)
    sender_email: Mapped[str] = mapped_column(String(254), nullable=False)
    password_encrypted: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_by: Mapped[UUID | None] = mapped_column(Uuid)


def is_platform_owner(user: Any) -> bool:
    """users.platform_admin only. An email match is not enough: anyone who
    can make an account could otherwise make one with the owner's email."""
    if user is None or getattr(user, "deleted_at", None) is not None:
        return False
    return bool(user.platform_admin)


def owners_email(email: str) -> bool:
    """Whether this is the platform owner's email (any letter case)."""
    digest = hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()
    return digest == OWNER_EMAIL_SHA256


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def platform_email(session: AsyncSession) -> PlatformEmailRow | None:
    return await session.get(PlatformEmailRow, PLATFORM_EMAIL_ID)


async def platform_mail(session: AsyncSession, settings: Settings) -> MailConfig | None:
    """The platform's sender; None until it is set (then nothing is sent)."""
    row = await platform_email(session)
    password = decrypt(settings, row.password_encrypted) if row else None
    if row is None or not password:
        return None
    return MailConfig(
        host=GMAIL_HOST,
        port=GMAIL_SSL_PORT,
        security="ssl",
        username=row.sender_email,
        password=password,
        sender_email=row.sender_email,
        sender_name=row.sender_name,
    )


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "company"
    return f"{base}-{secrets.token_hex(3)}"


async def new_company(
    session: AsyncSession, name: str, name_ar: str | None
) -> TenantRow:
    """A company with its Main branch; the session then works for it."""
    company = TenantRow(
        id=uuid4(),
        name=name,
        name_ar=name_ar,
        slug=_slug(name),
        status="ACTIVE",
        created_at=datetime.now(UTC),
    )
    session.add(company)
    await session.flush()
    await bind_company(session, company.id)
    session.add(
        BranchRow(id=uuid4(), name=DEFAULT_BRANCH_NAME, name_ar=DEFAULT_BRANCH_NAME_AR)
    )
    await session.flush()
    return company


async def new_invite(
    session: AsyncSession, company: UUID, email: str, by: UUID | None
) -> str:
    """Add an invite; returns its token (only its hash is stored)."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session.add(
        InviteRow(
            id=uuid4(),
            token_hash=_hash(token),
            tenant_id=company,
            email=email,
            created_at=now,
            expires_at=now + timedelta(days=INVITE_DAYS),
            created_by=by,
        )
    )
    await session.flush()
    return token


def invite_email(
    public_url: str | None,
    token: str,
    company: TenantRow,
    email: str,
    brand: Any = None,
) -> OutgoingEmail:
    """The invite, in Arabic and English, with a button; ``brand``: the
    company's look (email_layout.Brand), if it has one."""
    base = (public_url or "").rstrip("/")
    link = f"{base}/#/invite?token={token}"
    arabic = company.name_ar or company.name
    body = (
        f"أهلاً،\n\nاتعملك حساب في {arabic} على Relay. افتح الرابط ده واختار كلمة "
        f"سر، أو انضم بحسابك لو عندك حساب بنفس الإيميل:\n\n{link}\n\n"
        f"الرابط شغال {INVITE_DAYS} أيام.\n\n"
        f"Hello,\n\nYou have been invited to {company.name} on Relay. Open this "
        f"link to choose a password, or to join with your account if you already "
        f"have one:\n\n{link}\n\nThe link works for {INVITE_DAYS} days."
    )
    return OutgoingEmail(
        email,
        f"Relay: {company.name}",
        body,
        html=_invite_html(link, company, brand),
    )


def _invite_html(link: str, company: TenantRow, brand: Any) -> str:
    from datetime import date

    from relay.infrastructure import email_layout as layout

    color = brand.color if brand and brand.color else layout.BRAND
    arabic = company.name_ar or company.name
    safe = layout._e(link)

    def button(text: str) -> str:
        return (
            "<table role='presentation' cellpadding='0' cellspacing='0' "
            "style='margin:18px 0 10px'><tr>"
            f"<td align='center' bgcolor='{color}' style='border-radius:12px'>"
            f"<a href='{safe}' target='_blank' style='display:inline-block;"
            "padding:14px 26px;font-size:15px;font-weight:800;color:#FFFFFF;"
            f"text-decoration:none;font-family:{layout.UI}'>{layout._e(text)}</a>"
            "</td></tr></table>"
        )

    def block(rtl: bool, hello: str, line: str, action: str, days: str) -> str:
        side = "right" if rtl else "left"
        return (
            f"<div dir='{'rtl' if rtl else 'ltr'}' style='text-align:{side};"
            f"font-size:15px;line-height:1.75;color:{layout.INK}'>"
            f"<div style='font-weight:800;font-size:16px'>{layout._e(hello)}</div>"
            f"<div style='margin-top:6px'>{line}</div>"
            f"<div style='text-align:{side}'>{button(action)}</div>"
            f"<div style='font-size:12.5px;color:{layout.INK2};font-weight:600'>"
            f"{layout._e(days)}</div></div>"
        )

    arabic_part = block(
        True,
        "أهلاً،",
        f"اتعملك حساب في <strong>{layout._e(arabic)}</strong> على Relay. دوس على "
        "الزرار واختار كلمة سر، أو ادخل بحسابك لو عندك حساب بنفس الإيميل.",
        "افتح الدعوة",
        f"الرابط شغال {INVITE_DAYS} أيام، ومرة واحدة بس.",
    )
    english_part = block(
        False,
        "Hello,",
        f"You have been invited to <strong>{layout._e(company.name)}</strong> on "
        "Relay. Press the button to choose a password, or sign in with your "
        "account if you already have one with this email.",
        "Open the invite",
        f"The link works for {INVITE_DAYS} days, once.",
    )
    copy = (
        f"<div style='font-size:12px;color:{layout.INK2};line-height:1.6'>"
        "<div dir='rtl' style='text-align:right'>"
        "لو الزرار مافتحش، انسخ الرابط ده:</div>"
        "<div dir='ltr'>If the button does not open, copy this link:</div>"
        f"<div dir='ltr' style='margin-top:6px;font-family:{layout.MONO};"
        f"font-size:11.5px;color:{layout.INK};word-break:break-all'>{safe}</div></div>"
    )
    return layout.page(
        kind="Invitation · دعوة",
        stamp=date.today().isoformat(),
        badge=("INVITE", "brand"),
        title=arabic if arabic == company.name else f"{arabic} · {company.name}",
        subtitle="An invitation to join on Relay",
        sections=[arabic_part, english_part, copy],
        brand=brand,
    )


async def open_invite(session: AsyncSession, token: str) -> InviteRow | None:
    """A usable invite: not accepted, not expired, its company active."""
    if not 20 <= len(token) <= 128:
        return None
    row = await session.scalar(
        select(InviteRow).where(InviteRow.token_hash == _hash(token))
    )
    if row is None or row.accepted_at is not None:
        return None
    if _aware(row.expires_at) <= datetime.now(UTC):
        return None
    company = await session.get(TenantRow, row.tenant_id)
    if company is None or company.status != "ACTIVE":
        return None
    return row


async def join(session: AsyncSession, user_id: UUID, company: UUID) -> None:
    """Add a person to a company as its admin (nothing if already in it)."""
    found = await session.get(MembershipRow, (user_id, company))
    if found is None:
        session.add(
            MembershipRow(
                user_id=user_id,
                tenant_id=company,
                role="ADMIN",
                created_at=datetime.now(UTC),
            )
        )
        await session.flush()


async def companies_overview(
    session: AsyncSession, zone: ZoneInfo, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Every company with its numbers (never its receipts)."""
    from relay.infrastructure.models import DeviceRow, UserRow
    from relay.infrastructure.processing_models import ReceiptCandidateRow

    moment = now or datetime.now(UTC)
    month = moment.astimezone(zone).replace(day=1, hour=0, minute=0, second=0)
    every = all_tenants()

    async def counted(query: Any) -> dict[UUID, Any]:
        return {
            key: value
            for key, value in (
                await session.execute(query, execution_options=every)
            ).all()
        }

    branches = await counted(
        select(BranchRow.tenant_id, func.count())
        .where(BranchRow.active.is_(True))
        .group_by(BranchRow.tenant_id)
    )
    devices = await counted(
        select(DeviceRow.tenant_id, func.count())
        .where(DeviceRow.status == "ACTIVE", DeviceRow.deleted_at.is_(None))
        .group_by(DeviceRow.tenant_id)
    )
    seen = await counted(
        select(DeviceRow.tenant_id, func.max(DeviceRow.last_seen_at)).group_by(
            DeviceRow.tenant_id
        )
    )
    users = await counted(
        select(MembershipRow.tenant_id, func.count())
        .join(UserRow, UserRow.id == MembershipRow.user_id)
        .where(UserRow.deleted_at.is_(None))
        .group_by(MembershipRow.tenant_id)
    )
    receipts = await counted(
        select(ReceiptCandidateRow.tenant_id, func.count())
        .where(ReceiptCandidateRow.created_at >= month.astimezone(UTC))
        .group_by(ReceiptCandidateRow.tenant_id)
    )
    owners = {
        tenant: email
        for tenant, email in (
            await session.execute(
                select(MembershipRow.tenant_id, UserRow.email)
                .join(UserRow, UserRow.id == MembershipRow.user_id)
                .where(MembershipRow.role == "ADMIN", UserRow.deleted_at.is_(None))
                .order_by(MembershipRow.created_at.desc())
            )
        ).all()
    }
    pending = {
        tenant: email
        for tenant, email in (
            await session.execute(
                select(InviteRow.tenant_id, InviteRow.email)
                .where(InviteRow.accepted_at.is_(None), InviteRow.expires_at > moment)
                .order_by(InviteRow.created_at.desc())
            )
        ).all()
    }
    from relay.infrastructure.billing import PlanRow, state, stops_on

    plans = {plan.id: plan.name for plan in await session.scalars(select(PlanRow))}
    today = moment.astimezone(zone).date()
    rows = await session.scalars(select(TenantRow).order_by(TenantRow.created_at))
    items = []
    for company in rows:
        end = stops_on(company)
        last = seen.get(company.id)
        items.append(
            {
                "id": str(company.id),
                "name": company.name,
                "name_ar": company.name_ar,
                "status": company.status,
                "created_at": _aware(company.created_at).isoformat(),
                "owner_email": owners.get(company.id) or pending.get(company.id),
                "owner_pending": company.id not in owners and company.id in pending,
                "branches": branches.get(company.id, 0),
                "devices": devices.get(company.id, 0),
                "users": users.get(company.id, 0),
                "receipts_month": receipts.get(company.id, 0),
                "last_activity": _aware(last).isoformat() if last else None,
                "plan": (
                    {"id": str(company.plan_id), "name": plans[company.plan_id]}
                    if company.plan_id in plans
                    else None
                ),
                "paid_until": (
                    company.paid_until.isoformat() if company.paid_until else None
                ),
                "billing": state(company, today),
                "billing_active": company.billing_active,
                "stops_on": end.isoformat() if end else None,
            }
        )
    return items
