"""When a company's report emails go out, set by its admin: with each shift
close (as before), a daily summary at a set time (the 24 hours before it),
or both. The daily summary may go to its own addresses (none: the report
addresses). A company that works by date gets its day's report as it closes.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from relay.infrastructure.email_settings import get_setting, put_setting

KEY = "report.schedule"
SENT = "report.daily_sent"


@dataclass(frozen=True)
class Schedule:
    shift: bool = True
    daily: bool = False
    daily_at: str = "08:00"
    daily_to: str | None = None


async def load(session: AsyncSession) -> Schedule:
    row = await get_setting(session, KEY)
    try:
        saved: Any = json.loads(row.value) if row and row.value else {}
    except ValueError:
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    default = Schedule()
    return Schedule(
        shift=bool(saved.get("shift", default.shift)),
        daily=bool(saved.get("daily", default.daily)),
        daily_at=str(saved.get("daily_at") or default.daily_at),
        daily_to=saved.get("daily_to") or None,
    )


async def save(
    session: AsyncSession, schedule: Schedule, actor_id: UUID | None
) -> Schedule:
    await put_setting(session, KEY, json.dumps(asdict(schedule)), actor_id)
    return schedule


def daily_window(
    now: datetime, at: str, zone: ZoneInfo
) -> tuple[datetime, datetime] | None:
    """Once the local clock passes ``at`` today: the 24 hours before it."""
    hour, minute = (int(part) for part in at.split(":"))
    local = now.astimezone(zone)
    end = datetime.combine(local.date(), time(hour, minute), zone)
    if local < end:
        return None
    return (end - timedelta(days=1)).astimezone(UTC), end.astimezone(UTC)


async def send_daily_summaries(database: Any, settings: Any) -> int:
    """Each active company's daily summary, once a day after its time."""
    from relay.domain.operations import DateWindow
    from relay.infrastructure.company_settings import day_end
    from relay.infrastructure.daily_report import send_window_report
    from relay.infrastructure.email_settings import shift_close
    from relay.infrastructure.tenancy import active_tenants, branches_of

    zone = ZoneInfo(settings.receipt_timezone)
    now = datetime.now(UTC)
    async with database.session() as session:
        companies = await active_tenants(session)
    sent = 0
    for company in companies:
        async with database.session(company) as session:
            schedule = await load(session)
            if not schedule.daily or await day_end(session, company):
                continue  # off, or by date (its day's report goes as it closes)
            window = daily_window(now, schedule.daily_at, zone)
            if window is None:
                continue
            stamp = window[1].astimezone(zone).date().isoformat()
            done = await get_setting(session, SENT)
            if done is not None and done.value == stamp:
                continue
            # Marked before sending: a failing mailbox is not retried all day.
            await put_setting(session, SENT, stamp)
            branches = [row for row in await branches_of(session) if row.active]
            language = "en"
            if branches:
                _, _, language = await shift_close(session, branches[0].id)
            await session.commit()
        start, end = window
        try:
            delivered = await send_window_report(
                settings,
                start.astimezone(zone).date(),
                DateWindow(start, end, folder_time=True),
                language="ar" if language == "ar" else "en",
                to=schedule.daily_to,
                company=company,
            )
        except Exception as error:  # noqa: BLE001 - one company's mail fails alone
            print(f"Daily summary not sent ({type(error).__name__}).", flush=True)
            continue
        sent += int(delivered)
    return sent
