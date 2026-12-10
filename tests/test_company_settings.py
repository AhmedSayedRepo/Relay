"""How a company works, set by the platform owner: by shifts (as before) or
by date, one day per branch that closes by itself and is reported as a day."""

from datetime import UTC, date, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select

from relay.infrastructure.daily_report import _subject, render
from relay.infrastructure.operation_models import ShiftRow
from relay.infrastructure.report_language import translate
from relay.infrastructure.tenancy import DEFAULT_BRANCH_ID, DEFAULT_TENANT_ID
from tests.test_platform import _owner

URL = f"/api/v1/platform/companies/{DEFAULT_TENANT_ID}/settings"


async def test_the_owner_switches_a_company_to_days(app, client, auth_headers):
    mine = await client.get("/api/v1/company/settings", headers=auth_headers)
    assert mine.json() == {
        "period_mode": "shift",
        "day_ends_at": None,
        "language": "ar",
    }
    refused = await client.put(URL, headers=auth_headers, json={"period_mode": "day"})
    assert refused.status_code == 403  # the platform owner only

    await _owner(app)
    bad = await client.put(
        URL, headers=auth_headers, json={"period_mode": "day", "day_ends_at": "24:00"}
    )
    assert bad.status_code == 422
    saved = await client.put(
        URL, headers=auth_headers, json={"period_mode": "day", "day_ends_at": "04:00"}
    )
    assert saved.json() == {
        "period_mode": "day",
        "day_ends_at": "04:00",
        "language": "ar",
    }
    mine = await client.get("/api/v1/company/settings", headers=auth_headers)
    assert mine.json() == saved.json()
    # Midnight when no time is given.
    plain = await client.put(URL, headers=auth_headers, json={"period_mode": "day"})
    assert plain.json()["day_ends_at"] == "00:00"

    # No Close button by date: the day closes by itself.
    closing = await client.post(
        "/api/v1/shifts/close", headers=auth_headers, json={"language": "ar"}
    )
    assert closing.status_code == 409, closing.text

    back = await client.put(URL, headers=auth_headers, json={"period_mode": "shift"})
    assert back.json() == {
        "period_mode": "shift",
        "day_ends_at": None,
        "language": "ar",
    }


async def test_each_day_closes_by_itself_at_the_day_end(app, client, auth_headers):
    from relay.infrastructure.cli import auto_close_shift
    from relay.infrastructure.shifts import current

    await _owner(app)
    # The branch's own automatic close is off; by date it closes anyway.
    await client.put(
        URL, headers=auth_headers, json={"period_mode": "day", "day_ends_at": "00:01"}
    )
    zone = ZoneInfo(app.state.settings.receipt_timezone)
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        await current(session, zone, UUID(str(DEFAULT_BRANCH_ID)))
        for row in await session.scalars(select(ShiftRow)):
            row.opened_at = row.opened_at - timedelta(days=1)
        await session.commit()
    assert await auto_close_shift(app.state.database, app.state.settings) is True
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        closed = [
            (
                row.closed_at.tzinfo
                and row.closed_at
                or row.closed_at.replace(tzinfo=UTC)
            )
            .astimezone(zone)
            .strftime("%H:%M")
            for row in await session.scalars(
                select(ShiftRow).where(ShiftRow.closed_at.is_not(None))
            )
        ]
    assert closed == ["00:01"]


def test_a_day_is_reported_as_a_day():
    day = date(2026, 12, 9)
    summary = {"totals_by_currency": [], "final_transaction_count": 1}
    shift = {"number": 7, "span": "4:00 AM to 4:00 AM", "by_day": True}
    assert _subject(day, shift) == "Relay daily report: 2026-12-09"
    text, html = render(day, summary, {}, shift)
    assert "DAILY SUMMARY" in html and "SHIFT 7" not in html
    assert "Daily report" in html and "Shift report" not in html
    corrected = shift | {"correction": {"before": {}, "after": {}, "change": {}}}
    assert _subject(day, corrected) == "Relay daily correction: 2026-12-09"
    _, html = render(day, summary, {}, corrected)
    assert "DAY CORRECTED" in html and "Changed after the day closed" in html
    assert translate("Relay daily correction: 2026-12-09").startswith("تصحيح")
    # By shifts: unchanged.
    assert _subject(day, {"number": 7}) == "Relay shift report: 2026-12-09 shift 7"
