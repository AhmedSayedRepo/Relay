"""The platform owner's page (companies, sign-up requests, the platform's
email) and the public side: a company's sign-up request, an invite link."""

import smtplib
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from pydantic import BaseModel, EmailStr, Field, SecretStr
from sqlalchemy import func, select

from relay.application.account_recovery_ports import OutgoingEmail
from relay.application.errors import (
    AuthenticationFailed,
    Conflict,
    Forbidden,
    NotFound,
)
from relay.domain.users import Role, User
from relay.infrastructure.billing import (
    SUBSCRIPTION,
    PaymentRow,
    PlanRow,
    plan_view,
    record_payment,
    state,
    stops_on,
    usage,
)
from relay.infrastructure.branding import (
    KEEP,
    BadLogo,
    BrandingRow,
    logo_path,
    read_logo,
    save_branding,
)
from relay.infrastructure.config import Settings
from relay.infrastructure.email_settings import encrypt
from relay.infrastructure.mailer import SmtpMailer, send_quietly
from relay.infrastructure.models import UserRow
from relay.infrastructure.notices import NoticeRow, for_company
from relay.infrastructure.notices import view as notice_view
from relay.infrastructure.platform import (
    APPROVED,
    PENDING,
    PLATFORM_EMAIL_ID,
    REJECTED,
    PlatformEmailRow,
    SignupRequestRow,
    companies_overview,
    invite_email,
    is_platform_owner,
    join,
    new_company,
    new_invite,
    open_invite,
    platform_email,
    platform_mail,
)
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.security import Argon2Passwords
from relay.infrastructure.tenancy import (
    MembershipRow,
    TenantRow,
    across_companies,
    bind_company,
)
from relay.presentation.dependencies import (
    AuthenticatedUser,
    current_user,
    unit_of_work,
)
from relay.presentation.schemas import InputModel
from relay.presentation.throttle import LoginThrottle

Uow = Annotated[SqlUnitOfWork, Depends(unit_of_work)]


async def platform_owner(user: AuthenticatedUser, uow: Uow) -> User:
    """Only the platform owner manages the companies."""
    row = await uow.session.get(UserRow, user.id)
    if not is_platform_owner(row):
        raise Forbidden("Only the platform owner can do this.")
    # The owner's pages read and change every company's rows (payments,
    # branding, invites, notices), which row security walls per company.
    await across_companies(uow.session)
    return user


router = APIRouter(
    prefix="/platform",
    tags=["Platform"],
    dependencies=[Depends(current_user), Depends(platform_owner)],
)
public_router = APIRouter(tags=["Platform"])
Owner = Annotated[User, Depends(platform_owner)]


async def _mailer(request: Request, uow: SqlUnitOfWork) -> Any:
    """The platform's mailer: a test fake, else the platform Gmail. None
    while it is not set up."""
    if request.app.state.mailer is not None:
        return request.app.state.mailer
    config = await platform_mail(
        uow.session, cast(Settings, request.app.state.settings)
    )
    return SmtpMailer(config) if config else None


def _public_url(request: Request) -> str | None:
    return cast(Settings, request.app.state.settings).operator_public_url


class NewCompany(InputModel):
    name: str = Field(min_length=1, max_length=120)
    name_ar: str | None = Field(default=None, max_length=120)
    owner_email: EmailStr = Field(max_length=254)


class CompanyStatus(InputModel):
    status: Literal["ACTIVE", "SUSPENDED"]


@router.get("/companies")
async def list_companies(request: Request, uow: Uow) -> dict[str, Any]:
    zone = ZoneInfo(cast(Settings, request.app.state.settings).receipt_timezone)
    return {"items": await companies_overview(uow.session, zone)}


async def _invite(
    request: Request,
    uow: SqlUnitOfWork,
    background: BackgroundTasks,
    company: TenantRow,
    email: str,
    by: UUID,
    mailer: Any,
) -> None:
    from relay.infrastructure.branding import email_brand

    token = await new_invite(uow.session, company.id, email, by)
    # The company's logo and colour, when it has a look.
    brand = await email_brand(uow.session, company.id, _public_url(request))
    await uow.commit()
    background.add_task(
        send_quietly,
        mailer,
        invite_email(_public_url(request), token, company, email, brand),
    )


@router.post("/companies", status_code=status.HTTP_201_CREATED)
async def add_company(
    body: NewCompany,
    request: Request,
    uow: Uow,
    owner: Owner,
    background: BackgroundTasks,
) -> dict[str, str]:
    mailer = await _mailer(request, uow)
    if mailer is None:
        raise Conflict("Set up the platform email first.")
    company = await new_company(
        uow.session, body.name.strip(), (body.name_ar or "").strip() or None
    )
    email = str(body.owner_email).strip().lower()
    await _invite(request, uow, background, company, email, owner.id, mailer)
    return {"id": str(company.id)}


class InviteAgain(InputModel):
    # Left out: the address of the invite still waiting.
    email: EmailStr | None = None


@router.post("/companies/{company_id}/invite")
async def invite_again(
    company_id: UUID,
    body: InviteAgain,
    request: Request,
    uow: Uow,
    owner: Owner,
    background: BackgroundTasks,
) -> dict[str, str]:
    """Send the company's invite again, to the same or another address. Only
    the newest link works: earlier ones still waiting stop at once."""
    from relay.infrastructure.platform import InviteRow

    company = await _company(uow, company_id)
    mailer = await _mailer(request, uow)
    if mailer is None:
        raise Conflict("Set up the platform email first.")
    now = datetime.now(UTC)
    waiting = list(
        await uow.session.scalars(
            select(InviteRow)
            .where(
                InviteRow.tenant_id == company_id,
                InviteRow.accepted_at.is_(None),
                InviteRow.expires_at > now,
            )
            .order_by(InviteRow.created_at.desc())
        )
    )
    email = str(body.email).strip().lower() if body.email else None
    if email is None:
        if not waiting:
            raise HTTPException(422, "Write the email to invite.")
        email = waiting[0].email
    for row in waiting:
        row.expires_at = now
    await _invite(request, uow, background, company, email, owner.id, mailer)
    return {"email": email}


@router.patch("/companies/{company_id}")
async def change_company(
    company_id: UUID, body: CompanyStatus, uow: Uow, owner: Owner
) -> dict[str, str]:
    company = await uow.session.get(TenantRow, company_id)
    if company is None:
        raise NotFound("Company not found.")
    if body.status == "SUSPENDED" and (
        await uow.session.get(MembershipRow, (owner.id, company_id)) is not None
    ):
        # The owner would lock themselves out of the platform.
        raise Conflict("You cannot suspend a company you belong to.")
    company.status = body.status
    company.suspended_reason = "manual" if body.status == "SUSPENDED" else None
    await uow.commit()
    return {"id": str(company.id), "status": company.status}


def _request_view(row: SignupRequestRow) -> dict[str, Any]:
    created = (
        row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
    )
    return {
        "id": str(row.id),
        "company_name": row.company_name,
        "contact_name": row.contact_name,
        "email": row.email,
        "phone": row.phone,
        "branches": row.branches,
        "notes": row.notes,
        "created_at": created.isoformat(),
    }


@router.get("/requests")
async def list_requests(uow: Uow) -> dict[str, Any]:
    rows = await uow.session.scalars(
        select(SignupRequestRow)
        .where(SignupRequestRow.status == PENDING)
        .order_by(SignupRequestRow.created_at.desc())
    )
    return {"items": [_request_view(row) for row in rows]}


async def _pending(uow: SqlUnitOfWork, request_id: UUID) -> SignupRequestRow:
    row = await uow.session.get(SignupRequestRow, request_id)
    if row is None:
        raise NotFound("Request not found.")
    if row.status != PENDING:
        raise Conflict("This request was already answered.")
    return row


@router.post("/requests/{request_id}/approve")
async def approve_request(
    request_id: UUID,
    request: Request,
    uow: Uow,
    owner: Owner,
    background: BackgroundTasks,
) -> dict[str, str]:
    row = await _pending(uow, request_id)
    mailer = await _mailer(request, uow)
    if mailer is None:
        raise Conflict("Set up the platform email first.")
    company = await new_company(uow.session, row.company_name, None)
    row.status, row.tenant_id = APPROVED, company.id
    row.decided_at, row.decided_by = datetime.now(UTC), owner.id
    await _invite(request, uow, background, company, row.email, owner.id, mailer)
    return {"company_id": str(company.id)}


@router.post("/requests/{request_id}/reject")
async def reject_request(request_id: UUID, uow: Uow, owner: Owner) -> dict[str, str]:
    row = await _pending(uow, request_id)
    row.status = REJECTED
    row.decided_at, row.decided_by = datetime.now(UTC), owner.id
    await uow.commit()
    return {"status": REJECTED}


class PlatformEmailRequest(InputModel):
    sender_name: str = Field(min_length=1, max_length=120)
    sender_email: EmailStr = Field(max_length=254)
    app_password: SecretStr | None = Field(default=None, max_length=200)


def _email_view(row: PlatformEmailRow | None) -> dict[str, Any]:
    return {
        "sender_name": row.sender_name if row else "Relay",
        "sender_email": row.sender_email if row else "",
        "password_set": bool(row and row.password_encrypted),
    }


@router.get("/email")
async def get_platform_email(uow: Uow) -> dict[str, Any]:
    return _email_view(await platform_email(uow.session))


@router.put("/email")
async def put_platform_email(
    body: PlatformEmailRequest, request: Request, uow: Uow, owner: Owner
) -> dict[str, Any]:
    row = await platform_email(uow.session)
    # Gmail shows app passwords in groups of four; spaces are not part of it.
    password = (
        "".join(body.app_password.get_secret_value().split())
        if body.app_password
        else ""
    )
    if not password and (row is None or not row.password_encrypted):
        raise Conflict("Enter the Gmail app password.")
    if row is None:
        row = PlatformEmailRow(id=PLATFORM_EMAIL_ID)
        uow.session.add(row)
    row.sender_name = body.sender_name.strip()
    row.sender_email = str(body.sender_email).strip().lower()
    if password:
        row.password_encrypted = encrypt(
            cast(Settings, request.app.state.settings), password
        )
    row.updated_at, row.updated_by = datetime.now(UTC), owner.id
    await uow.commit()
    return _email_view(row)


@router.post("/email/test")
async def test_platform_email(
    request: Request, uow: Uow, owner: Owner
) -> dict[str, str]:
    config = await platform_mail(
        uow.session, cast(Settings, request.app.state.settings)
    )
    if config is None:
        raise Conflict("Save the platform email first.")
    body = (
        "This is a test email from the Relay platform. It works.\n\n"
        "دي رسالة تجريبية من منصة Relay. الإعدادات شغالة."
    )
    try:
        await SmtpMailer(config).send(
            OutgoingEmail(owner.email, "Relay test email", body)
        )
    except smtplib.SMTPAuthenticationError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Gmail rejected the address or app password.",
        ) from None
    except (OSError, smtplib.SMTPException):
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Could not reach the email server. Try again.",
        ) from None
    return {"sent_to": owner.email}


# Plans and subscriptions ---------------------------------------------------


class PlanBody(InputModel):
    name: str = Field(min_length=1, max_length=60)
    price: Decimal = Field(ge=0, le=10_000_000, max_digits=12, decimal_places=2)
    max_devices: int | None = Field(default=None, ge=1, le=10_000)
    max_branches: int | None = Field(default=None, ge=1, le=10_000)
    max_users: int | None = Field(default=None, ge=1, le=10_000)


@router.get("/plans")
async def list_plans(uow: Uow) -> dict[str, Any]:
    used = {
        plan: count
        for plan, count in (
            await uow.session.execute(
                select(TenantRow.plan_id, func.count())
                .where(TenantRow.plan_id.is_not(None))
                .group_by(TenantRow.plan_id)
            )
        ).all()
    }
    plans = await uow.session.scalars(select(PlanRow).order_by(PlanRow.price))
    return {"items": [plan_view(plan, used.get(plan.id, 0)) for plan in plans]}


@router.post("/plans", status_code=status.HTTP_201_CREATED)
async def add_plan(body: PlanBody, uow: Uow) -> dict[str, Any]:
    plan = PlanRow(id=uuid4(), created_at=datetime.now(UTC), **_plan_fields(body))
    uow.session.add(plan)
    await uow.commit()
    return plan_view(plan)


def _plan_fields(body: PlanBody) -> dict[str, Any]:
    fields = body.model_dump()
    fields["name"] = body.name.strip()
    return fields


@router.patch("/plans/{plan_id}")
async def change_plan(plan_id: UUID, body: PlanBody, uow: Uow) -> dict[str, Any]:
    plan = await uow.session.get(PlanRow, plan_id)
    if plan is None:
        raise NotFound("Plan not found.")
    for key, value in _plan_fields(body).items():
        setattr(plan, key, value)
    await uow.commit()
    return plan_view(plan)


async def _company(uow: SqlUnitOfWork, company_id: UUID) -> TenantRow:
    company = await uow.session.get(TenantRow, company_id)
    if company is None:
        raise NotFound("Company not found.")
    return company


@router.get("/companies/{company_id}/subscription")
async def company_subscription(company_id: UUID, uow: Uow) -> dict[str, Any]:
    company = await _company(uow, company_id)
    payments = await uow.session.scalars(
        select(PaymentRow)
        .where(PaymentRow.tenant_id == company_id)
        .order_by(PaymentRow.paid_on.desc(), PaymentRow.created_at.desc())
        .limit(20)
    )
    return {
        "plan_id": str(company.plan_id) if company.plan_id else None,
        "paid_until": company.paid_until.isoformat() if company.paid_until else None,
        "billing_active": company.billing_active,
        "payments": [
            {
                "id": str(item.id),
                "paid_on": item.paid_on.isoformat(),
                "amount": float(item.amount),
                "months": item.months,
                "note": item.note,
            }
            for item in payments
        ],
    }


class SubscriptionChange(InputModel):
    # Off: no end date and no payments; left out: as is.
    billing_active: bool | None = None
    # A new end date for the paid period; left out: as is.
    paid_until: date | None = None


@router.put("/companies/{company_id}/subscription")
async def change_subscription(
    company_id: UUID, body: SubscriptionChange, request: Request, uow: Uow
) -> dict[str, Any]:
    """Switch the subscription on or off, or move its end date."""
    company = await _company(uow, company_id)
    if body.billing_active is not None:
        company.billing_active = body.billing_active
    if body.paid_until is not None:
        company.paid_until = body.paid_until
    zone = ZoneInfo(cast(Settings, request.app.state.settings).receipt_timezone)
    today = datetime.now(zone).date()
    end = stops_on(company)
    if company.suspended_reason == SUBSCRIPTION and (end is None or today < end):
        # Switched off, or paid further: it works again.
        company.status, company.suspended_reason = "ACTIVE", None
    await uow.commit()
    return {
        "billing_active": company.billing_active,
        "paid_until": company.paid_until.isoformat() if company.paid_until else None,
        "status": company.status,
    }


class CompanyDetails(InputModel):
    name: str = Field(min_length=2, max_length=120)
    name_ar: str | None = Field(default=None, max_length=120)


@router.put("/companies/{company_id}/details")
async def change_details(
    company_id: UUID, body: CompanyDetails, uow: Uow
) -> dict[str, str | None]:
    """The company's names (English and Arabic)."""
    company = await _company(uow, company_id)
    company.name = body.name.strip()
    company.name_ar = (body.name_ar or "").strip() or None
    await uow.commit()
    return {"name": company.name, "name_ar": company.name_ar}


class PlanChoice(InputModel):
    plan_id: UUID | None


@router.put("/companies/{company_id}/plan")
async def choose_plan(company_id: UUID, body: PlanChoice, uow: Uow) -> dict[str, Any]:
    company = await _company(uow, company_id)
    if (
        body.plan_id is not None
        and await uow.session.get(PlanRow, body.plan_id) is None
    ):
        raise NotFound("Plan not found.")
    company.plan_id = body.plan_id
    if body.plan_id is None and company.suspended_reason == SUBSCRIPTION:
        # No plan: nothing to renew, so it works again.
        company.status, company.suspended_reason = "ACTIVE", None
    await uow.commit()
    return {"plan_id": str(company.plan_id) if company.plan_id else None}


class PaymentBody(InputModel):
    amount: Decimal = Field(gt=0, le=10_000_000, max_digits=12, decimal_places=2)
    months: int = Field(ge=1, le=36)
    paid_on: date
    note: str | None = Field(default=None, max_length=200)


@router.post("/companies/{company_id}/payments", status_code=status.HTTP_201_CREATED)
async def add_payment(
    company_id: UUID, body: PaymentBody, request: Request, uow: Uow, owner: Owner
) -> dict[str, Any]:
    company = await _company(uow, company_id)
    if company.plan_id is None:
        raise Conflict("Choose a plan for this company first.")
    zone = ZoneInfo(cast(Settings, request.app.state.settings).receipt_timezone)
    if body.paid_on > datetime.now(zone).date():
        raise Conflict("The payment date cannot be in the future.")
    paid_until = await record_payment(
        uow.session,
        company,
        amount=body.amount,
        months=body.months,
        paid_on=body.paid_on,
        note=(body.note or "").strip() or None,
        by=owner.id,
    )
    await uow.commit()
    return {"paid_until": paid_until.isoformat(), "status": company.status}


class LogoUpload(InputModel):
    data: str = Field(max_length=360_000)  # base64 of up to 256 KB
    type: Literal["image/png", "image/jpeg", "image/webp"]


class BrandingBody(InputModel):
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    # Left out: the logo stays; null: no logo.
    logo: LogoUpload | None = None
    # The logo as a faint watermark on the portal's pages; left out: as is.
    watermark: bool | None = None
    # The portal's accent and text colour on the main colour; left out: as
    # they are; null: the portal's own (from the main colour; white).
    accent: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    text_color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")


def _branding_view(company_id: UUID, row: BrandingRow | None) -> dict[str, Any]:
    return {
        "color": row.color if row else None,
        "accent": row.accent if row else None,
        "text_color": row.text_color if row else None,
        "logo_url": logo_path(company_id, row),
        "watermark": row.watermark if row and row.watermark is not None else True,
    }


@router.get("/companies/{company_id}/branding")
async def company_branding(company_id: UUID, uow: Uow) -> dict[str, Any]:
    await _company(uow, company_id)
    return _branding_view(company_id, await uow.session.get(BrandingRow, company_id))


@router.put("/companies/{company_id}/branding")
async def put_company_branding(
    company_id: UUID, body: BrandingBody, uow: Uow, owner: Owner
) -> dict[str, Any]:
    """The company's logo and main colour (platform owner only)."""
    await _company(uow, company_id)
    keep = "logo" not in body.model_fields_set
    logo = None
    if body.logo is not None:
        try:
            logo = read_logo(body.logo.data, body.logo.type)
        except BadLogo as error:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)
            ) from None
    row = await save_branding(
        uow.session,
        company_id,
        color=body.color,
        logo=logo,
        logo_type=body.logo.type if body.logo else None,
        keep_logo=keep,
        by=owner.id,
        watermark=body.watermark,
        accent=body.accent if "accent" in body.model_fields_set else KEEP,
        text_color=(body.text_color if "text_color" in body.model_fields_set else KEEP),
    )
    await uow.commit()
    return _branding_view(company_id, row)


class CompanySettingsBody(InputModel):
    period_mode: Literal["shift", "day"]
    # Day mode: when each day closes, local "HH:MM" (none: midnight).
    day_ends_at: str | None = Field(
        default=None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
    )
    # The portal's language for the company's staff; left out: as is.
    language: Literal["ar", "en"] | None = None


@router.get("/companies/{company_id}/settings")
async def company_settings(company_id: UUID, uow: Uow) -> dict[str, Any]:
    from relay.infrastructure.company_settings import view

    return view(await _company(uow, company_id))


@router.put("/companies/{company_id}/settings")
async def put_company_settings(
    company_id: UUID, body: CompanySettingsBody, uow: Uow
) -> dict[str, Any]:
    """How the company works: by shifts, or by date (platform owner only)."""
    from relay.infrastructure.company_settings import MIDNIGHT, view

    company = await _company(uow, company_id)
    company.period_mode = body.period_mode
    company.day_ends_at = (
        (body.day_ends_at or MIDNIGHT) if body.period_mode == "day" else None
    )
    if body.language:
        company.default_language = body.language
    await uow.commit()
    return view(company)


class NoticeBody(InputModel):
    # None: every company.
    company_id: UUID | None = None
    text: str = Field(min_length=1, max_length=500)
    level: Literal["info", "warning", "urgent"] = "info"


class NoticeChange(InputModel):
    active: bool | None = None
    text: str | None = Field(default=None, min_length=1, max_length=500)
    level: Literal["info", "warning", "urgent"] | None = None


@router.get("/notices")
async def list_notices(uow: Uow) -> dict[str, Any]:
    """Every message to the companies, newest first."""
    rows = await uow.session.scalars(
        select(NoticeRow).order_by(NoticeRow.created_at.desc()).limit(200)
    )
    names = {
        row.id: row.name_ar or row.name
        for row in await uow.session.scalars(select(TenantRow))
    }
    return {
        "items": [
            notice_view(row, names.get(row.tenant_id) if row.tenant_id else None)
            for row in rows
        ]
    }


@router.post("/notices", status_code=status.HTTP_201_CREATED)
async def add_notice(body: NoticeBody, uow: Uow, owner: Owner) -> dict[str, Any]:
    """A message to one company (or all), shown in its portal at once."""
    company = await _company(uow, body.company_id) if body.company_id else None
    now = datetime.now(UTC)
    row = NoticeRow(
        id=uuid4(),
        tenant_id=body.company_id,
        text=body.text.strip(),
        level=body.level,
        active=True,
        created_at=now,
        updated_at=now,
        created_by=owner.id,
    )
    uow.session.add(row)
    await uow.commit()
    return notice_view(row, (company.name_ar or company.name) if company else None)


async def _notice(uow: SqlUnitOfWork, notice_id: UUID) -> NoticeRow:
    row = await uow.session.get(NoticeRow, notice_id)
    if row is None:
        raise NotFound("Message not found.")
    return row


@router.patch("/notices/{notice_id}")
async def change_notice(
    notice_id: UUID, body: NoticeChange, uow: Uow
) -> dict[str, Any]:
    """Switch a message on or off, or change its text or type."""
    row = await _notice(uow, notice_id)
    if body.active is not None:
        row.active = body.active
    if body.text is not None:
        row.text = body.text.strip()
    if body.level is not None:
        row.level = body.level
    row.updated_at = datetime.now(UTC)
    await uow.commit()
    return notice_view(row)


@router.delete("/notices/{notice_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notice(notice_id: UUID, uow: Uow) -> None:
    await uow.session.delete(await _notice(uow, notice_id))
    await uow.commit()


company_router = APIRouter(tags=["Platform"], dependencies=[Depends(current_user)])


@company_router.get("/notices")
async def my_notices(uow: Uow) -> dict[str, Any]:
    """The platform owner's switched-on messages to the signed-in company."""
    from relay.infrastructure.tenancy import current_tenant

    rows = await for_company(uow.session, current_tenant(uow.session))
    return {"items": [notice_view(row) for row in rows]}


@company_router.get("/company/settings")
async def my_company_settings(uow: Uow) -> dict[str, Any]:
    """How the signed-in company works (shifts or by date)."""
    from relay.infrastructure.company_settings import view
    from relay.infrastructure.tenancy import current_tenant

    company_id = current_tenant(uow.session)
    return view(await uow.session.get(TenantRow, company_id) if company_id else None)


@company_router.get("/branding")
async def my_branding(uow: Uow) -> dict[str, Any]:
    """The signed-in company's logo and colour (none: Relay's look)."""
    from relay.infrastructure.tenancy import current_tenant

    company_id = current_tenant(uow.session)
    if company_id is None:
        return {
            "color": None,
            "accent": None,
            "text_color": None,
            "logo_url": None,
            "watermark": True,
        }
    return _branding_view(company_id, await uow.session.get(BrandingRow, company_id))


@public_router.get("/branding/{company_id}/logo")
async def company_logo(company_id: UUID, uow: Uow, v: str | None = None) -> Response:
    """A company's logo, public: emails show it without signing in."""
    row = await uow.session.get(BrandingRow, company_id)
    if row is None or row.logo is None or row.logo_type is None:
        raise NotFound("No logo.")
    fixed = v is not None and v == row.logo_version
    return Response(
        content=row.logo,
        media_type=row.logo_type,
        headers={
            "Cache-Control": (
                "public, max-age=31536000, immutable"
                if fixed
                else "public, max-age=300"
            ),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


@company_router.get("/subscription")
async def my_subscription(request: Request, uow: Uow) -> dict[str, Any]:
    """The signed-in company's plan, until when it is paid, and its usage."""
    from relay.infrastructure.tenancy import current_tenant

    company_id = current_tenant(uow.session)
    company = await uow.session.get(TenantRow, company_id) if company_id else None
    if company is None:
        raise NotFound("Company not found.")
    plan = await uow.session.get(PlanRow, company.plan_id) if company.plan_id else None
    zone = ZoneInfo(cast(Settings, request.app.state.settings).receipt_timezone)
    used = await usage(uow.session, company.id)
    end = stops_on(company) if plan else None
    return {
        "plan": {"name": plan.name} if plan else None,
        "paid_until": (
            company.paid_until.isoformat()
            if plan and company.paid_until and company.billing_active
            else None
        ),
        "state": state(company, datetime.now(zone).date()) if plan else "none",
        "stops_on": end.isoformat() if end else None,
        "usage": {
            kind: {
                "used": used[kind],
                "max": getattr(plan, f"max_{kind}") if plan else None,
            }
            for kind in ("devices", "branches", "users")
        },
    }


# Public side ---------------------------------------------------------------

MAX_PENDING = 200  # all companies together: a flood of requests is refused


class SignupRequestBody(InputModel):
    company_name: str = Field(min_length=1, max_length=120)
    contact_name: str = Field(min_length=1, max_length=120)
    email: EmailStr = Field(max_length=254)
    phone: str = Field(pattern=r"^[0-9+ ]{8,20}$")
    branches: int = Field(ge=1, le=500)
    notes: str | None = Field(default=None, max_length=1000)


@public_router.post("/signup-requests", status_code=status.HTTP_202_ACCEPTED)
async def request_signup(
    body: SignupRequestBody, request: Request, uow: Uow, background: BackgroundTasks
) -> dict[str, str]:
    email = str(body.email).strip().lower()
    session = uow.session
    waiting = await session.scalar(
        select(func.count())
        .select_from(SignupRequestRow)
        .where(SignupRequestRow.status == PENDING)
    )
    if (waiting or 0) >= MAX_PENDING:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Try again later.")
    already = await session.scalar(
        select(SignupRequestRow.id).where(
            SignupRequestRow.email == email, SignupRequestRow.status == PENDING
        )
    )
    if already is None:  # the same company sending twice: one request
        session.add(
            SignupRequestRow(
                id=uuid4(),
                company_name=body.company_name.strip(),
                contact_name=body.contact_name.strip(),
                email=email,
                phone=body.phone.strip(),
                branches=body.branches,
                notes=(body.notes or "").strip() or None,
                status=PENDING,
                created_at=datetime.now(UTC),
            )
        )
        await uow.commit()
        mailer = await _mailer(request, uow)
        if mailer is not None:
            owners = [
                row.email
                for row in await session.scalars(
                    select(UserRow).where(UserRow.deleted_at.is_(None))
                )
                if is_platform_owner(row)
            ]
            text = (
                f"طلب اشتراك جديد من {body.company_name.strip()} "
                f"({body.contact_name.strip()}). افتح صفحة المنصة في Relay.\n\n"
                f"New sign-up request from {body.company_name.strip()}. Open the "
                "Platform page in Relay."
            )
            for address in owners:
                background.add_task(
                    send_quietly,
                    mailer,
                    OutgoingEmail(address, "Relay: new sign-up request", text),
                )
    return {"status": "received"}


class InviteView(BaseModel):
    company: str
    email: str
    existing: bool


async def _existing(uow: SqlUnitOfWork, email: str) -> UserRow | None:
    row = await uow.session.scalar(select(UserRow).where(UserRow.email == email))
    return row if row is not None and row.deleted_at is None else None


@public_router.get("/invites/{token}", response_model=InviteView)
async def show_invite(token: str, uow: Uow) -> InviteView:
    invite = await open_invite(uow.session, token)
    if invite is None:
        raise NotFound("This link has expired or was already used.")
    company = await uow.session.get(TenantRow, invite.tenant_id)
    assert company is not None
    return InviteView(
        company=company.name_ar or company.name,
        email=invite.email,
        existing=await _existing(uow, invite.email) is not None,
    )


class AcceptInvite(InputModel):
    password: SecretStr | None = Field(default=None, max_length=1024)


async def _prove_login(
    request: Request, found: UserRow, password: SecretStr | None
) -> None:
    throttle = cast(LoginThrottle, request.app.state.login_throttle)
    account = str(found.id)
    wait = throttle.password_check_wait(account)
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many wrong passwords. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    given = password.get_secret_value() if password else ""
    passwords = cast(Argon2Passwords, request.app.state.passwords)
    if not given or not await passwords.verify(given, found.password_hash):
        throttle.password_check_failed(account)
        raise AuthenticationFailed("Wrong password.")


@public_router.post("/invites/{token}/accept", status_code=status.HTTP_204_NO_CONTENT)
async def accept_invite(
    token: str, body: AcceptInvite, request: Request, uow: Uow
) -> None:
    invite = await open_invite(uow.session, token)
    if invite is None:
        raise NotFound("This link has expired or was already used.")
    found = await _existing(uow, invite.email)
    if found is not None:
        # The login may not be the invited person's: anyone who can add a
        # user could have made it with this email and a password they know.
        # Joining it to the company needs that login's own password.
        await _prove_login(request, found, body.password)
        await join(uow.session, found.id, invite.tenant_id)
    else:
        password = body.password.get_secret_value() if body.password else ""
        if not 12 <= len(password) <= 1024:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Password must contain 12 to 1024 characters.",
            )
        # The new person joins the invite's company (users.add uses it).
        await bind_company(uow.session, invite.tenant_id)
        await uow.users.add(
            User(
                id=uuid4(),
                email=invite.email,
                password_hash=await request.app.state.passwords.hash(password),
                is_active=True,
                created_at=datetime.now(UTC),
                role=Role.ADMIN,
            )
        )
    invite.accepted_at = datetime.now(UTC)
    await uow.commit()
