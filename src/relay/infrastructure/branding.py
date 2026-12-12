"""A company's look: its logo and one main colour, set by the platform owner,
shown in the portal, the shift report email and the receipts app. In the
portal the company may also pick an accent (the side menu's edges and marks)
and the text colour on its main colour; the platform owner or the company's
admin sets those.

Logos are small images kept in the database and served at a public,
versioned URL (an email's image has no sign-in). They are not secret.
"""

from __future__ import annotations

import base64
import hashlib
import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, LargeBinary, String, Uuid, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from relay.infrastructure.database import Base
from relay.infrastructure.email_layout import Brand
from relay.infrastructure.tenancy import TenantRow

LOGO_TYPES = {
    "image/png": b"\x89PNG",
    "image/jpeg": b"\xff\xd8\xff",
    "image/webp": b"RIFF",
}
LOGO_MOST = 256 * 1024
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class BrandingRow(Base):
    __tablename__ = "company_branding"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    color: Mapped[str | None] = mapped_column(String(7))
    # The portal only: the side menu's edges and marks; none: from the colour.
    accent: Mapped[str | None] = mapped_column(String(7))
    # The portal only: text on the main colour; none: white.
    text_color: Mapped[str | None] = mapped_column(String(7))
    logo: Mapped[bytes | None] = mapped_column(LargeBinary)
    logo_type: Mapped[str | None] = mapped_column(String(20))
    # Changes with each new logo, so browsers and emails fetch the new one.
    logo_version: Mapped[str | None] = mapped_column(String(16))
    # The logo, faint, in the middle of every portal page (when there is one).
    watermark: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_by: Mapped[UUID | None] = mapped_column(Uuid)


class Keep:
    """A value left out of a change: the saved one stays."""


KEEP = Keep()


async def save_colors(
    session: AsyncSession,
    company: UUID,
    *,
    color: str | None,
    accent: str | None,
    text_color: str | None,
    by: UUID | None,
) -> BrandingRow:
    """Only the portal's colours (the logo and watermark stay)."""
    return await save_branding(
        session,
        company,
        color=color,
        logo=None,
        logo_type=None,
        keep_logo=True,
        by=by,
        accent=accent,
        text_color=text_color,
    )


class BadLogo(ValueError):
    pass


def read_logo(data: str, kind: str) -> bytes:
    """A base64 logo checked for its type (by its first bytes) and size."""
    magic = LOGO_TYPES.get(kind)
    if magic is None:
        raise BadLogo("The logo must be PNG, JPG or WebP.")
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise BadLogo("The logo could not be read.") from None
    if len(raw) > LOGO_MOST:
        raise BadLogo("The logo is larger than 256 KB.")
    if not raw.startswith(magic) or (kind == "image/webp" and raw[8:12] != b"WEBP"):
        raise BadLogo("The logo must be PNG, JPG or WebP.")
    return raw


async def save_branding(
    session: AsyncSession,
    company: UUID,
    *,
    color: str | None,
    logo: bytes | None,
    logo_type: str | None,
    keep_logo: bool,
    by: UUID | None,
    watermark: bool | None = None,
    accent: str | None | Keep = KEEP,
    text_color: str | None | Keep = KEEP,
) -> BrandingRow:
    row = await session.get(BrandingRow, company)
    if row is None:
        row = BrandingRow(tenant_id=company)
        session.add(row)
    row.color = color.lower() if color else None
    if not isinstance(accent, Keep):
        row.accent = accent.lower() if accent else None
    if not isinstance(text_color, Keep):
        row.text_color = text_color.lower() if text_color else None
    if not keep_logo:
        row.logo, row.logo_type = logo, logo_type if logo else None
        row.logo_version = hashlib.sha256(logo).hexdigest()[:16] if logo else None
    if watermark is not None:
        row.watermark = watermark
    elif row.watermark is None:
        row.watermark = True
    row.updated_at, row.updated_by = datetime.now(UTC), by
    await session.flush()
    return row


def logo_path(company: UUID, row: BrandingRow | None) -> str | None:
    if row is None or row.logo is None:
        return None
    return f"/api/v1/branding/{company}/logo?v={row.logo_version}"


def _channel(value: int) -> float:
    v = value / 255
    return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4


def readable(color: str, target: float = 7.0) -> str:
    """The colour darkened until white text on it reaches ``target`` contrast
    (as the portal does)."""
    rgb = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    for _ in range(40):
        light = (
            0.2126 * _channel(rgb[0])
            + 0.7152 * _channel(rgb[1])
            + 0.0722 * _channel(rgb[2])
        )
        if 1.05 / (light + 0.05) >= target:
            break
        rgb = [round(part * 0.92) for part in rgb]
    return "#" + "".join(f"{part:02x}" for part in rgb)


async def email_brand(
    session: AsyncSession, company: UUID | None, public_url: str | None
) -> Brand | None:
    """The company's look for its emails; None: Relay's."""
    if company is None:
        return None
    tenant = await session.get(TenantRow, company)
    row = await session.get(BrandingRow, company)
    if tenant is None or row is None or (row.color is None and row.logo is None):
        return None
    path = logo_path(company, row)
    return Brand(
        name=tenant.name_ar or tenant.name,
        color=readable(row.color) if row.color else None,
        logo_url=site_root(public_url) + path if path and public_url else None,
    )


def site_root(public_url: str | None) -> str:
    """The server's own address from the portal's public URL, which ends in
    /operator (the logo is served under /api/v1, not under the portal)."""
    from urllib.parse import urlsplit

    parts = urlsplit(public_url or "")
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""


async def device_branding(
    session: AsyncSession, company: UUID | None
) -> dict[str, str | None]:
    tenant = await session.get(TenantRow, company) if company else None
    row = await session.get(BrandingRow, company) if company else None
    if tenant is None or row is None or (row.color is None and row.logo is None):
        return {"name": None, "color": None, "logo_url": None, "logo_version": None}
    return {
        "name": tenant.name_ar or tenant.name,
        "color": readable(row.color) if row.color else None,
        "logo_url": logo_path(tenant.id, row),
        "logo_version": row.logo_version,
    }
