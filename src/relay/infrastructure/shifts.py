"""Cashier shifts, per branch. Each branch has one open shift at a time; it
stays open until someone closes it, and closing opens the next one. Shift
numbers run on per branch and never start again at 1 on a new day (Shift 1,
2, 3 ...). Times are kept to the minute, so a closing
minute ends one shift and starts the next with no overlap."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from relay.infrastructure.operation_models import ShiftRow


class ShiftJustOpened(Exception):
    """The open shift started this minute: closing it would leave an empty
    shift (a double click on Close)."""


def _minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def as_dict(row: ShiftRow) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "branch_id": str(row.branch_id) if row.branch_id else None,
        "day": row.day.isoformat(),
        "number": row.number,
        "opened_at": _aware(row.opened_at).isoformat(),
        "closed_at": _aware(row.closed_at).isoformat() if row.closed_at else None,
        "closed_by": str(row.closed_by) if row.closed_by else None,
        "note": row.note,
        "open": row.closed_at is None,
        "adjusted": adjusted(row.reported),
    }


def adjusted(reported: dict[str, Any] | None) -> dict[str, Any] | None:
    """What changed after the shift closed: its numbers at close and now."""
    if not isinstance(reported, dict) or not reported.get("corrections"):
        return None
    first, last = reported.get("first"), reported.get("last")
    corrections = reported["corrections"]
    return {
        "before": first,
        "after": last,
        "at": corrections[-1].get("at"),
        "emailed": any(item.get("emailed") for item in corrections),
    }


async def _open(
    session: AsyncSession, moment: datetime, zone: ZoneInfo, branch: UUID
) -> ShiftRow:
    day = moment.astimezone(zone).date()
    last = await session.scalar(
        select(func.max(ShiftRow.number)).where(ShiftRow.branch_id == branch)
    )
    row = ShiftRow(
        id=uuid4(),
        branch_id=branch,
        day=day,
        number=int(last or 0) + 1,
        opened_at=moment,
    )
    session.add(row)
    await session.flush()
    return row


async def current(session: AsyncSession, zone: ZoneInfo, branch: UUID) -> ShiftRow:
    """The branch's open shift; the first one starts at the beginning of today."""
    row = await session.scalar(
        select(ShiftRow)
        .where(ShiftRow.branch_id == branch, ShiftRow.closed_at.is_(None))
        .order_by(ShiftRow.opened_at)
    )
    if row is not None:
        return row
    today = datetime.now(UTC).astimezone(zone).date()
    start = datetime.combine(today, time.min, zone).astimezone(UTC)
    row = await _open(session, start, zone, branch)
    await session.commit()
    return row


async def of_day(
    session: AsyncSession, day: date, zone: ZoneInfo, branch: UUID
) -> list[ShiftRow]:
    await current(session, zone, branch)
    rows = await session.scalars(
        select(ShiftRow)
        .where(ShiftRow.branch_id == branch, ShiftRow.day == day)
        .order_by(ShiftRow.opened_at)
    )
    return list(rows)


async def of_days(
    session: AsyncSession, first: date, last: date, zone: ZoneInfo, branch: UUID
) -> list[ShiftRow]:
    """Every shift that started from ``first`` to ``last``, newest first."""
    await current(session, zone, branch)
    rows = await session.scalars(
        select(ShiftRow)
        .where(
            ShiftRow.branch_id == branch, ShiftRow.day >= first, ShiftRow.day <= last
        )
        .order_by(ShiftRow.opened_at.desc())
    )
    return list(rows)


async def close(
    session: AsyncSession,
    actor_id: UUID | None,
    note: str | None,
    zone: ZoneInfo,
    branch: UUID,
    at: datetime | None = None,
) -> tuple[ShiftRow, ShiftRow]:
    """Close the branch's open shift now (or at ``at``) and open the next one
    at the same minute. No actor: closed automatically."""
    shift = await current(session, zone, branch)
    now = _minute(at or datetime.now(UTC))
    if now <= _aware(shift.opened_at):
        raise ShiftJustOpened
    shift.closed_at = now
    shift.closed_by = actor_id
    shift.note = (note or "").strip()[:500] or None
    await session.flush()
    following = await _open(session, now, zone, branch)
    await session.commit()
    return shift, following


async def close_when_due(
    session: AsyncSession,
    zone: ZoneInfo,
    at: time,
    branch: UUID,
    now: datetime | None = None,
) -> tuple[ShiftRow, ShiftRow] | None:
    """The automatic close: once the clock passes ``at`` (local time), the
    branch's open shift closes at ``at`` if it opened before then."""
    moment = now or datetime.now(UTC)
    local = moment.astimezone(zone)
    due = datetime.combine(local.date(), at, zone)
    if local < due:
        return None
    shift = await current(session, zone, branch)
    if _aware(shift.opened_at) >= due.astimezone(UTC):
        return None
    note = f"Closed automatically at {at.strftime('%H:%M')}"
    return await close(session, None, note, zone, branch, due.astimezone(UTC))
