"""A phone's disconnections, worked out from its stored contacts.

A gap is a silence of at least the threshold between two contacts (or after
the last one, while it lasts). Its cause comes from the first heartbeat
report right after it, and a fix is offered only when that report confirms
it (see ``domain.phone_fixes``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from relay.domain.phone_fixes import PhoneFix, confirmed_fixes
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
    begin before ``start`` and run up to ``end`` plus the report window."""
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
    # Still silent: from the last contact (or the window's start when there
    # is none) to now, or to the window's end.
    until = min(end, now)
    since = times[-1] if times else start
    if since < until and until - since >= threshold:
        gaps.append(Gap(since, until, True, "unknown", None, ()))
    return gaps


def working_part(
    gap: Gap, zone: ZoneInfo, starts: int = 9, ends: int = 23
) -> tuple[datetime, datetime] | None:
    """The gap clipped to working hours on the local day of its end; None
    when no part of it falls inside them."""
    day = gap.end.astimezone(zone).date()
    opens = datetime.combine(day, time(starts), zone)
    closes = datetime.combine(day, time(ends), zone)
    clipped = (max(gap.start, opens), min(gap.end, closes))
    return clipped if clipped[0] < clipped[1] else None
