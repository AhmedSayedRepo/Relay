"""How a company works, set by the platform owner: by shifts (the cashier
closes each one, or it closes at the branch's set time) or by date (one day
per branch, closed by itself at the day's end and reported like a shift)."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from relay.infrastructure.tenancy import TenantRow

MODES = ("shift", "day")
LANGUAGES = ("ar", "en")
CLOCK = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
MIDNIGHT = "00:00"


def view(company: TenantRow | None) -> dict[str, Any]:
    mode = company.period_mode if company and company.period_mode in MODES else "shift"
    language = company.default_language if company else None
    return {
        "period_mode": mode,
        "day_ends_at": (
            (company.day_ends_at or MIDNIGHT) if company and mode == "day" else None
        ),
        "language": language if language in LANGUAGES else "ar",
    }


async def day_end(session: AsyncSession, company: UUID | None) -> str | None:
    """When the company's day closes ("HH:MM"); None: it works by shifts."""
    row = await session.get(TenantRow, company) if company else None
    settings = view(row)
    return settings["day_ends_at"] if settings["period_mode"] == "day" else None
