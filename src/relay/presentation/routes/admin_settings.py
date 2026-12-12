"""Admin-only email settings: sender name, Gmail address and app password."""

import smtplib
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    SecretStr,
    TypeAdapter,
    field_validator,
)

from relay.application.account_recovery_ports import OutgoingEmail
from relay.application.errors import Conflict
from relay.infrastructure.config import Settings
from relay.infrastructure.email_settings import (
    load_row,
    mail_config,
    recipient,
    save,
    save_recipient,
    save_shift_close,
    shift_close,
)
from relay.infrastructure.mailer import SmtpMailer
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.presentation.dependencies import (
    AuthenticatedUser,
    current_user,
    unit_of_work,
)
from relay.presentation.schemas import InputModel

router = APIRouter(
    prefix="/settings", tags=["Settings"], dependencies=[Depends(current_user)]
)
Uow = Annotated[SqlUnitOfWork, Depends(unit_of_work)]


class EmailSettingsResponse(BaseModel):
    sender_name: str
    sender_email: str
    report_email: str | None
    password_set: bool
    # portal: these settings; server: SMTP from the server's .env; none: off.
    source: str


MAX_REPORT_EMAILS = 8
_EMAIL = TypeAdapter(EmailStr)


def report_addresses(value: str | None) -> str | None:
    """Check each comma-separated address; store them as "a@x.com, b@y.com"."""
    parts = [part.strip().lower() for part in (value or "").split(",")]
    addresses = list(dict.fromkeys(part for part in parts if part))
    if len(addresses) > MAX_REPORT_EMAILS:
        raise ValueError(f"At most {MAX_REPORT_EMAILS} report emails.")
    for address in addresses:
        _EMAIL.validate_python(address)
    return ", ".join(addresses) or None


class EmailSettingsRequest(InputModel):
    # Printable text only: it goes into the email's From header.
    sender_name: str = Field(
        min_length=1, max_length=120, pattern=r"^[^\x00-\x1f\x7f<>\"]+$"
    )
    sender_email: EmailStr = Field(max_length=254)
    # Empty keeps the saved app password.
    app_password: SecretStr | None = Field(default=None, max_length=200)
    # One or more addresses, comma separated: "a@x.com, b@y.com".
    report_email: str | None = Field(default=None, max_length=254)

    @field_validator("report_email")
    @classmethod
    def _addresses(cls, value: str | None) -> str | None:
        return report_addresses(value)


class TestEmailResponse(BaseModel):
    sent_to: str


async def _view(request: Request, uow: SqlUnitOfWork) -> EmailSettingsResponse:
    settings = cast(Settings, request.app.state.settings)
    row = await load_row(uow.session)
    config = await mail_config(uow.session, settings)
    source = "none"
    if config is not None:
        source = "server"
        if row is not None and config.sender_email == row.sender_email:
            source = "portal"
    return EmailSettingsResponse(
        sender_name=row.sender_name if row else "Relay",
        sender_email=row.sender_email if row else (settings.smtp_from or ""),
        # The server's report address belongs to the main company only, as
        # in mail_config: another company does not see it.
        report_email=(row.report_email if row else None)
        or (config.report_email if config else None),
        password_set=bool(row and row.password_encrypted),
        source=source,
    )


@router.get("/email", response_model=EmailSettingsResponse)
async def get_email_settings(request: Request, uow: Uow) -> EmailSettingsResponse:
    return await _view(request, uow)


@router.put("/email", response_model=EmailSettingsResponse)
async def put_email_settings(
    body: EmailSettingsRequest, request: Request, uow: Uow, user: AuthenticatedUser
) -> EmailSettingsResponse:
    settings = cast(Settings, request.app.state.settings)
    row = await load_row(uow.session)
    # Gmail shows app passwords in groups of four; spaces are not part of it.
    password = (
        "".join(body.app_password.get_secret_value().split())
        if body.app_password
        else ""
    )
    if not password and (row is None or not row.password_encrypted):
        raise Conflict("Enter the Gmail app password.")
    await save(
        uow.session,
        settings,
        sender_name=body.sender_name.strip(),
        sender_email=str(body.sender_email).strip().lower(),
        password=password or None,
        report_email=body.report_email,
        actor_id=user.id,
    )
    return await _view(request, uow)


@router.post("/email/test", response_model=TestEmailResponse)
async def send_test_email(
    request: Request, uow: Uow, user: AuthenticatedUser
) -> TestEmailResponse:
    settings = cast(Settings, request.app.state.settings)
    config = await mail_config(uow.session, settings)
    if config is None:
        raise Conflict("Save the email settings first.")
    to = config.report_email or user.email
    body = (
        "This is a test email from Relay. Your email settings work.\n\n"
        "هذه رسالة تجريبية من Relay. إعدادات البريد تعمل."
    )
    try:
        await SmtpMailer(config).send(OutgoingEmail(to, "Relay test email", body))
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
    return TestEmailResponse(sent_to=to)


class RecipientSettings(BaseModel):
    # Who receipts must be sent to. Empty name: the check is off.
    name: str
    phone: str | None


class RecipientRequest(InputModel):
    name: str = Field(default="", max_length=60, pattern=r"^[^\x00-\x1f\x7f<>]*$")
    phone: str | None = Field(default=None, pattern=r"^01\d{9}$")


@router.get("/recipient", response_model=RecipientSettings)
async def get_recipient(uow: Uow) -> RecipientSettings:
    found = await recipient(uow.session)
    return RecipientSettings(
        name=found[0] if found else "", phone=found[1] if found else None
    )


@router.put("/recipient", response_model=RecipientSettings)
async def put_recipient(
    body: RecipientRequest, uow: Uow, user: AuthenticatedUser
) -> RecipientSettings:
    name = " ".join(body.name.split())
    await save_recipient(uow.session, name, body.phone if name else None, user.id)
    return await get_recipient(uow)


class ShiftCloseSettings(BaseModel):
    # When on, the open shift closes by itself every day at this local time.
    time: str | None
    enabled: bool
    language: Literal["en", "ar"]


class ShiftCloseRequest(InputModel):
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    enabled: bool = True
    language: Literal["en", "ar"] = "en"


@router.get("/shift-close", response_model=ShiftCloseSettings)
async def get_shift_close(uow: Uow) -> ShiftCloseSettings:
    """The chosen branch's automatic close (the only branch's when there is
    one)."""
    from relay.infrastructure.tenancy import shift_branch

    at, on, language = await shift_close(uow.session, await shift_branch(uow.session))
    return ShiftCloseSettings(
        time=at, enabled=on, language="ar" if language == "ar" else "en"
    )


@router.put("/shift-close", response_model=ShiftCloseSettings)
async def put_shift_close(
    body: ShiftCloseRequest, uow: Uow, user: AuthenticatedUser
) -> ShiftCloseSettings:
    from relay.infrastructure.tenancy import shift_branch

    branch = await shift_branch(uow.session)
    if branch is None:
        raise HTTPException(422, "Choose a branch: the automatic close is per branch.")
    await save_shift_close(
        uow.session, branch, body.time, body.enabled, body.language, user.id
    )
    return await get_shift_close(uow)


class ReportSchedule(InputModel):
    # With each shift close, a daily summary at ``daily_at``, or both.
    shift: bool = True
    daily: bool = False
    daily_at: str = Field(default="08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    # The daily summary's own addresses; none: the report addresses.
    daily_to: str | None = Field(default=None, max_length=254 * 2)

    @field_validator("daily_to")
    @classmethod
    def _daily_addresses(cls, value: str | None) -> str | None:
        return report_addresses(value)


@router.get("/report-schedule", response_model=ReportSchedule)
async def get_report_schedule(uow: Uow) -> ReportSchedule:
    """When the company's report emails go out."""
    from dataclasses import asdict

    from relay.infrastructure.report_schedule import load

    return ReportSchedule(**asdict(await load(uow.session)))


@router.put("/report-schedule", response_model=ReportSchedule)
async def put_report_schedule(
    body: ReportSchedule, uow: Uow, user: AuthenticatedUser
) -> ReportSchedule:
    from relay.infrastructure.report_schedule import Schedule, save

    if not body.shift and not body.daily:
        raise HTTPException(422, "Choose when the report is sent.")
    await save(uow.session, Schedule(**body.model_dump()), user.id)
    await uow.commit()
    return body


_COLOR = r"^#[0-9a-fA-F]{6}$"


class ColorsRequest(InputModel):
    # The company's main colour, accent and text on the main colour; null:
    # the portal's own.
    color: str | None = Field(default=None, pattern=_COLOR)
    accent: str | None = Field(default=None, pattern=_COLOR)
    text_color: str | None = Field(default=None, pattern=_COLOR)


@router.put("/colors")
async def put_colors(
    body: ColorsRequest, uow: Uow, user: AuthenticatedUser
) -> dict[str, str | None]:
    """The signed-in company's portal colours (its admin; the logo is the
    platform owner's)."""
    from relay.infrastructure.branding import save_colors
    from relay.infrastructure.tenancy import current_tenant

    company = current_tenant(uow.session)
    if company is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No company is chosen.")
    row = await save_colors(
        uow.session,
        company,
        color=body.color,
        accent=body.accent,
        text_color=body.text_color,
        by=user.id,
    )
    await uow.commit()
    return {"color": row.color, "accent": row.accent, "text_color": row.text_color}
