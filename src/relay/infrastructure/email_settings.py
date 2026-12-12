"""Sender email settings entered by an admin in the portal (like QA Studio's
Gmail sender): sender name, Gmail address and app password. The password is
stored encrypted and is never sent back to the browser.

Each company has its own (and its own small settings, AppSettingRow). Work
done without a company (a command run by hand) uses the main company's, as
before companies existed. Password-reset emails never use these: they go
through the platform's sender or the server's .env SMTP (routes/auth.py)."""

import base64
import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import (
    DateTime,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    Uuid,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from relay.infrastructure.config import Settings
from relay.infrastructure.database import Base
from relay.infrastructure.mailer import MailConfig
from relay.infrastructure.tenancy import DEFAULT_TENANT_ID, TenantScoped, current_tenant

GMAIL_HOST = "smtp.gmail.com"
GMAIL_SSL_PORT = 465


class EmailSettingsRow(TenantScoped, Base):
    """One per company."""

    __tablename__ = "email_settings"
    __table_args__ = (PrimaryKeyConstraint("tenant_id"),)

    sender_name: Mapped[str] = mapped_column(String(120), nullable=False)
    sender_email: Mapped[str] = mapped_column(String(254), nullable=False)
    smtp_host: Mapped[str] = mapped_column(String(253), nullable=False)
    smtp_port: Mapped[int] = mapped_column(Integer, nullable=False)
    smtp_security: Mapped[str] = mapped_column(String(16), nullable=False)
    password_encrypted: Mapped[str | None] = mapped_column(Text)
    report_email: Mapped[str | None] = mapped_column(String(254))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[UUID | None] = mapped_column(Uuid)


class AppSettingRow(TenantScoped, Base):
    """Small admin settings kept as text, e.g. who receipts must be sent to;
    each company has its own."""

    __tablename__ = "app_settings"
    __table_args__ = (PrimaryKeyConstraint("tenant_id", "key"),)

    key: Mapped[str] = mapped_column(String(64))
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[UUID | None] = mapped_column(Uuid)


def company(session: AsyncSession) -> UUID:
    """The company whose settings a session reads: its own, else (no company:
    a password reset, a command run by hand) the main company's."""
    return current_tenant(session) or DEFAULT_TENANT_ID


async def get_setting(session: AsyncSession, key: str) -> AppSettingRow | None:
    row: AppSettingRow | None = await session.scalar(
        select(AppSettingRow).where(
            AppSettingRow.tenant_id == company(session), AppSettingRow.key == key
        )
    )
    return row


async def put_setting(
    session: AsyncSession, key: str, value: str, actor_id: UUID | None = None
) -> AppSettingRow:
    """Set (not commit) one of the company's settings."""
    row = await get_setting(session, key)
    if row is None:
        row = AppSettingRow(tenant_id=company(session), key=key)
        session.add(row)
    row.value = value
    row.updated_at = datetime.now(UTC)
    row.updated_by = actor_id
    return row


RECIPIENT_NAME = "recipient_name"
RECIPIENT_PHONE = "recipient_phone"
# The automatic close time is per branch (branches.close_at/close_on); the
# report language is the company's.
SHIFT_CLOSE_LANGUAGE = "shift_close_language"


async def shift_close(
    session: AsyncSession, branch: UUID | None = None
) -> tuple[str | None, bool, str]:
    """(time "HH:MM" or None, on, report language) of a branch's automatic
    shift close. A saved time stays when it is turned off. The report
    language is the company's."""
    from relay.infrastructure.tenancy import BranchRow

    setting = await get_setting(session, SHIFT_CLOSE_LANGUAGE)
    language = setting.value if setting is not None else None
    row = await session.get(BranchRow, branch) if branch is not None else None
    if row is None:
        return None, False, language or "en"
    return row.close_at or None, bool(row.close_on and row.close_at), language or "en"


async def save_shift_close(
    session: AsyncSession,
    branch: UUID,
    at: str | None,
    on: bool,
    language: str,
    actor_id: UUID,
) -> None:
    from relay.infrastructure.tenancy import BranchRow

    row = await session.get(BranchRow, branch)
    if row is not None:
        row.close_at = at or None
        row.close_on = on
    await put_setting(session, SHIFT_CLOSE_LANGUAGE, language, actor_id)
    await session.commit()


async def recipient(session: AsyncSession) -> tuple[str, str | None] | None:
    """The account receipts must be sent to: (name, phone), or None when the
    admin has not set it (then the check is skipped)."""
    rows = {
        row.key: row.value
        for row in await session.scalars(
            select(AppSettingRow).where(
                AppSettingRow.tenant_id == company(session),
                AppSettingRow.key.in_((RECIPIENT_NAME, RECIPIENT_PHONE)),
            )
        )
    }
    name = rows.get(RECIPIENT_NAME, "").strip()
    return (name, rows.get(RECIPIENT_PHONE) or None) if name else None


async def save_recipient(
    session: AsyncSession, name: str, phone: str | None, actor_id: UUID
) -> None:
    for key, value in ((RECIPIENT_NAME, name), (RECIPIENT_PHONE, phone or "")):
        await put_setting(session, key, value, actor_id)
    await session.commit()


def _fernet(settings: Settings) -> Fernet:
    secret = settings.jwt_secret.get_secret_value().encode("utf-8")
    key = hashlib.sha256(b"relay-email-settings:" + secret).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(settings: Settings, password: str) -> str:
    return _fernet(settings).encrypt(password.encode("utf-8")).decode("ascii")


def decrypt(settings: Settings, value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _fernet(settings).decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None  # e.g. JWT_SECRET changed: the admin enters it again


async def load_row(session: AsyncSession) -> EmailSettingsRow | None:
    row: EmailSettingsRow | None = await session.scalar(
        select(EmailSettingsRow).where(EmailSettingsRow.tenant_id == company(session))
    )
    return row


def env_config(settings: Settings) -> MailConfig | None:
    if not settings.smtp_host or not settings.smtp_from:
        return None
    password = settings.smtp_password
    return MailConfig(
        host=settings.smtp_host,
        port=settings.smtp_port,
        security=settings.smtp_security,
        username=settings.smtp_username,
        password=password.get_secret_value() if password else None,
        sender_email=settings.smtp_from,
        sender_name="Relay",
        report_email=settings.daily_report_email,
    )


async def mail_config(session: AsyncSession, settings: Settings) -> MailConfig | None:
    """Portal settings first (when complete), else the server's .env SMTP.
    The server's report address (DAILY_REPORT_EMAIL) receives the main
    company's reports only: another company's reports go to the address it
    set itself, or nowhere, never to someone else's mailbox."""
    server_reports = company(session) == DEFAULT_TENANT_ID
    fallback_report = settings.daily_report_email if server_reports else None
    row = await load_row(session)
    if row is not None:
        password = decrypt(settings, row.password_encrypted)
        if password:
            return MailConfig(
                host=row.smtp_host,
                port=row.smtp_port,
                security="ssl" if row.smtp_security == "ssl" else "starttls",
                username=row.sender_email,
                password=password,
                sender_email=row.sender_email,
                sender_name=row.sender_name,
                report_email=row.report_email or fallback_report,
            )
    config = env_config(settings)
    if config is not None and not server_reports:
        config = replace(config, report_email=None)
    return config


async def save(
    session: AsyncSession,
    settings: Settings,
    *,
    sender_name: str,
    sender_email: str,
    password: str | None,
    report_email: str | None,
    actor_id: UUID,
) -> EmailSettingsRow:
    row = await load_row(session)
    if row is None:
        row = EmailSettingsRow(
            tenant_id=company(session),
            smtp_host=GMAIL_HOST,
            smtp_port=GMAIL_SSL_PORT,
            smtp_security="ssl",
        )
        session.add(row)
    row.sender_name = sender_name
    row.sender_email = sender_email
    row.report_email = report_email
    if password:
        row.password_encrypted = encrypt(settings, password)
    row.updated_at = datetime.now(UTC)
    row.updated_by = actor_id
    await session.commit()
    return row
