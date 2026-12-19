"""A phone's disconnections, worked out from its stored contacts.

A gap is a silence of at least the threshold between two contacts (or after
the last one, while it lasts). Its cause comes from the first heartbeat
report right after it, and a fix is offered only when that report confirms
it (see ``domain.phone_fixes``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from relay.application.errors import NotFound
from relay.domain.phone_fixes import PhoneFix, confirmed_fixes
from relay.infrastructure.agent_repository import SqlAgentRepository
from relay.infrastructure.models import DeviceRow
from relay.infrastructure.phone_health import gap_reason

SMS_THRESHOLD = timedelta(minutes=30)
PHONE_THRESHOLD = timedelta(hours=1)
REPORT_WINDOW = timedelta(minutes=20)

# Battery and background fixes only explain a phone Android closed.
_CLOSED = {"app_killed", "force_stopped"}
_ANY_CAUSE = {"sms_permission_off", "notification_access_off"}


@dataclass(frozen=True, slots=True)
class Gap:
    start: datetime
    end: datetime
    open: bool
    cause: str
    detail: str | None
    fixes: tuple[PhoneFix, ...]


def _explain(
    contacts: Sequence[tuple[datetime, dict[str, Any] | None]],
    start: datetime,
    end: datetime,
    threshold: timedelta,
    sms_phone: bool,
) -> tuple[str, str | None, tuple[PhoneFix, ...]]:
    for at, report in contacts:
        if at < end:
            continue
        if at - end > REPORT_WINDOW:
            break
        if not isinstance(report, dict):
            continue
        found = gap_reason(report, start, end, threshold)
        if found is None:
            break
        cause = str(found["reason"])
        # "The phone was on and the app kept running" is only shown when the
        # report has a boot time and the exit list (the app sends the list on
        # Android 11+ only); without them the data shows no cause.
        if cause == "no_internet" and not (
            report.get("boot_at") and isinstance(report.get("exits"), list)
        ):
            cause = "unknown"
        detail = found.get("detail")
        fixes: tuple[PhoneFix, ...] = ()
        if sms_phone:
            fixes = tuple(
                fix
                for fix in confirmed_fixes(report)
                if fix.cause in _ANY_CAUSE or cause in _CLOSED
            )
        return cause, None if detail is None else str(detail), fixes
    return "unknown", None, ()


def connection_gaps(
    contacts: Sequence[tuple[datetime, dict[str, Any] | None]],
    start: datetime,
    end: datetime,
    threshold: timedelta,
    sms_phone: bool,
    now: datetime,
) -> list[Gap]:
    """The silences overlapping ``[start, end)``, unclipped. ``contacts`` may
    begin before ``start`` and run past ``end`` (up to the first contact after
    it plus the report window) so a gap gets its real end and cause. A gap is
    open only when it is still going on at ``now``."""
    ordered = sorted(contacts, key=lambda item: item[0])
    # Contacts at the same second (a coalesced request and a heartbeat) are
    # one moment: silence is measured only between distinct times.
    times = sorted({at for at, _ in ordered})
    gaps: list[Gap] = []
    for before, after in zip(times, times[1:], strict=False):
        if after - before >= threshold and before < end and after > start:
            cause, detail, fixes = _explain(
                ordered, before, after, threshold, sms_phone
            )
            gaps.append(Gap(before, after, False, cause, detail, fixes))
    # Still silent: no contact after the last one, and the silence reaches
    # now. (A past day's gap that a later contact ended is closed above.)
    since = times[-1] if times else start
    if since < end and since < now and now - since >= threshold:
        gaps.append(Gap(since, now, True, "unknown", None, ()))
    return gaps


def working_part(
    gap: Gap,
    zone: ZoneInfo,
    starts: int = 9,
    ends: int = 23,
    minimum: timedelta = timedelta(0),
) -> tuple[datetime, datetime] | None:
    """The gap's part inside working hours, over every local day it touches.

    Only a day's part at least ``minimum`` long counts; the result runs from
    the start of the first such part to the end of the last. None when no
    day has one."""
    first = gap.start.astimezone(zone).date()
    last = gap.end.astimezone(zone).date()
    parts: list[tuple[datetime, datetime]] = []
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        opens = datetime.combine(day, time(starts), zone)
        closes = datetime.combine(day, time(ends), zone)
        clipped = (max(gap.start, opens), min(gap.end, closes))
        if clipped[0] < clipped[1] and clipped[1] - clipped[0] >= minimum:
            parts.append(clipped)
    return (parts[0][0], parts[-1][1]) if parts else None


def _sms_enabled(settings: dict[str, Any]) -> bool:
    collectors = settings.get("collectors")
    sms = collectors.get("sms") if isinstance(collectors, dict) else None
    return isinstance(sms, dict) and sms.get("enabled") is True


async def day_connection(
    session: AsyncSession,
    device_id: UUID,
    day: date,
    zone: ZoneInfo,
    now: datetime,
) -> dict[str, Any]:
    """One local day of a phone's connection log, for the bank SMS page.

    Gaps are never clipped. A phone with no stored contact anywhere near the
    day reports no gaps: without data we cannot tell it was disconnected."""
    device = await session.get(DeviceRow, device_id)
    if device is None or device.deleted_at is not None:
        raise NotFound("Device not found.")
    agents = SqlAgentRepository(session)
    sms_phone = _sms_enabled((await agents.configuration(device_id)).settings)
    threshold = SMS_THRESHOLD if sms_phone else PHONE_THRESHOLD
    start = datetime.combine(day, time(0), zone)
    end = datetime.combine(day + timedelta(days=1), time(0), zone)
    # The first contact at or after the day's end closes a gap that runs past
    # midnight, and its report explains it.
    following = await agents.first_contact_at_or_after(device_id, end)
    reach = max(end, following) if following else end
    contacts = await agents.contacts_between(
        device_id, start - timedelta(days=1), reach + REPORT_WINDOW
    )
    inside = [at for at, _ in contacts if start <= at < end]
    log_starts = await agents.earliest_contact(device_id)
    gaps = (
        []
        if not contacts or day > now.astimezone(zone).date()
        else connection_gaps(contacts, start, end, threshold, sms_phone, now)
    )
    return {
        "device_id": str(device_id),
        "device_name": device.name,
        "day": day.isoformat(),
        "sms_phone": sms_phone,
        "threshold_minutes": int(threshold.total_seconds() // 60),
        # Nothing is known before this: the log was not kept, or was purged.
        "log_starts": (
            log_starts.astimezone(zone).isoformat() if log_starts else None
        ),
        "contacts": len(inside),
        "first_at": inside[0].astimezone(zone).isoformat() if inside else None,
        "last_at": inside[-1].astimezone(zone).isoformat() if inside else None,
        "gaps": [
            {
                "from": gap.start.astimezone(zone).isoformat(),
                "to": gap.end.astimezone(zone).isoformat(),
                "minutes": int((gap.end - gap.start).total_seconds() // 60),
                "open": gap.open,
                "cause": gap.cause,
                "detail": gap.detail,
                "fixes": [
                    {"cause": fix.cause, "en": fix.en, "ar": fix.ar}
                    for fix in gap.fixes
                ],
            }
            for gap in gaps
        ],
    }
