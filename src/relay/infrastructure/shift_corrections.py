"""Corrections to closed shifts.

A shift's report counts the receipts confirmed when it closed. A receipt of
that shift can still be confirmed later: its bank SMS arrives the next day,
or someone brings it back from Rejected. The shift's numbers then change on
the dashboard. Each closed shift keeps what its report said (``reported``);
when its numbers move, the change is recorded (the dashboard marks the
shift) and a correction email goes out with the difference and the updated
Excel list.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from relay.domain.operations import DateWindow
from relay.infrastructure.config import Settings
from relay.infrastructure.database import Database
from relay.infrastructure.operation_models import ShiftRow
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.tenancy import bind_branch, unbind

# Shifts closed longer ago than this are not watched any more.
WATCH = timedelta(days=14)


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def window(row: ShiftRow) -> DateWindow:
    assert row.closed_at is not None
    return DateWindow(_aware(row.opened_at), _aware(row.closed_at), folder_time=True)


async def totals(session: AsyncSession, row: ShiftRow) -> dict[str, Any]:
    """The shift's confirmed receipts now: how many, and money per currency."""
    data = await SqlUnitOfWork(session).operations.dashboard(window(row))
    money: dict[str, str] = {}
    items = data.get("totals_by_currency")
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("currency"):
            money[str(item["currency"])] = f"{Decimal(str(item['amount'])):.2f}"
    count = data.get("final_transaction_count")
    return {"count": int(count) if isinstance(count, int) else 0, "money": money}


def difference(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """``after`` minus ``before``: receipts and money per currency."""
    money: dict[str, str] = {}
    old, new = before.get("money") or {}, after.get("money") or {}
    for currency in sorted(set(old) | set(new)):
        change = Decimal(new.get(currency, "0")) - Decimal(old.get(currency, "0"))
        if change:
            money[currency] = f"{change:.2f}"
    return {"count": int(after["count"]) - int(before["count"]), "money": money}


async def record_close(database: Database, shift_id: str) -> dict[str, Any] | None:
    """Keep what the shift's report says, once, when it closes."""
    async with database.session() as session:
        row = await session.get(ShiftRow, _uuid(shift_id))
        if row is None or row.closed_at is None or row.reported is not None:
            return None
        await bind_branch(session, row.branch_id)
        now = await totals(session, row)
        row.reported = {
            "first": now,
            "last": now,
            "at": datetime.now(UTC).isoformat(),
            "corrections": [],
        }
        await session.commit()
        return now


def _uuid(value: str) -> Any:
    from uuid import UUID

    return UUID(str(value))


async def check(
    settings: Settings, database: Database, now: datetime | None = None
) -> int:
    """Record and email every closed shift whose numbers changed since its
    last report. Returns how many shifts changed."""
    from relay.infrastructure.daily_report import send_shift_report
    from relay.infrastructure.email_settings import shift_close
    from relay.infrastructure.shifts import as_dict

    moment = now or datetime.now(UTC)
    changed: list[tuple[dict[str, Any], dict[str, Any]]] = []
    async with database.session() as session:
        rows = await session.scalars(
            select(ShiftRow).where(
                ShiftRow.closed_at.is_not(None),
                ShiftRow.closed_at >= moment - WATCH,
                ShiftRow.reported.is_not(None),
            )
        )
        for row in rows:
            reported = dict(row.reported or {})
            last = reported.get("last")
            if not isinstance(last, dict):
                continue
            # Count this shift's branch only.
            await bind_branch(session, row.branch_id)
            current = await totals(session, row)
            unbind(session)
            if current == last:
                continue
            correction: dict[str, Any] = {
                "at": moment.isoformat(),
                "before": last,
                "after": current,
                "change": difference(last, current),
            }
            reported["last"] = current
            reported["corrections"] = [*reported.get("corrections", []), correction]
            row.reported = reported
            changed.append((as_dict(row), correction))
        await session.commit()
        _, _, language = await shift_close(session)
    for shift, correction in changed:
        sent = await send_shift_report(
            settings, shift | {"correction": correction}, language
        )
        if sent:
            await _mark_emailed(database, shift["id"], correction["at"])
        print(
            f"Shift {shift['number']} changed after it closed: "
            f"{correction['change']}" + (" (correction emailed)" if sent else ""),
            flush=True,
        )
    return len(changed)


async def _mark_emailed(database: Database, shift_id: str, at: str) -> None:
    async with database.session() as session:
        row = await session.get(ShiftRow, _uuid(shift_id))
        if row is None or not isinstance(row.reported, dict):
            return
        reported = dict(row.reported)
        reported["corrections"] = [
            item | ({"emailed": True} if item.get("at") == at else {})
            for item in reported.get("corrections", [])
        ]
        row.reported = reported
        await session.commit()
