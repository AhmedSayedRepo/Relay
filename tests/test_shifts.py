"""Cashier shifts: open until closed; closing opens the next one."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from relay.infrastructure.operation_models import ShiftRow
from relay.infrastructure.tenancy import DEFAULT_BRANCH_ID, DEFAULT_TENANT_ID

MAIN = DEFAULT_BRANCH_ID


@pytest.mark.asyncio
async def test_closing_a_shift_opens_the_next_one(client, auth_headers, app):
    first = await client.get("/api/v1/shifts", headers=auth_headers)
    assert first.status_code == 200, first.text
    items = first.json()["items"]
    assert [item["number"] for item in items] == [1] and items[0]["open"] is True
    # Shift 1 opens at midnight; right after midnight closing it would be "the
    # same minute" (shift_just_opened), so start it a few minutes earlier.
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        row = await session.scalar(select(ShiftRow))
        row.opened_at = row.opened_at - timedelta(minutes=5)
        await session.commit()
    closed = await client.post(
        "/api/v1/shifts/close", headers=auth_headers, json={"note": "evening"}
    )
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert body["closed"]["number"] == 1 and body["closed"]["note"] == "evening"
    assert body["opened"]["number"] == 2 and body["opened"]["open"] is True
    assert body["closed"]["closed_at"] == body["opened"]["opened_at"]
    after = await client.get("/api/v1/shifts", headers=auth_headers)
    shifts = after.json()["items"]
    assert [(item["number"], item["open"]) for item in shifts] == [
        (1, False),
        (2, True),
    ]
    assert after.json()["open"]["number"] == 2
    # A second click in the same minute does not leave an empty shift.
    again = await client.post("/api/v1/shifts/close", headers=auth_headers, json={})
    assert again.status_code == 409
    assert again.json()["error"]["message"] == "shift_just_opened"
    still = await client.get("/api/v1/shifts", headers=auth_headers)
    assert [item["number"] for item in still.json()["items"]] == [1, 2]


async def test_the_automatic_close_time_is_a_setting(client, auth_headers):
    saved = await client.put(
        "/api/v1/settings/shift-close",
        json={"time": "02:00", "language": "ar"},
        headers=auth_headers,
    )
    assert saved.status_code == 200
    assert saved.json() == {"time": "02:00", "enabled": True, "language": "ar"}
    paused = await client.put(
        "/api/v1/settings/shift-close",
        json={"time": "02:00", "enabled": False, "language": "ar"},
        headers=auth_headers,
    )
    # Off keeps the time.
    assert paused.json() == {"time": "02:00", "enabled": False, "language": "ar"}
    bad = await client.put(
        "/api/v1/settings/shift-close", json={"time": "25:00"}, headers=auth_headers
    )
    assert bad.status_code == 422
    off = await client.put(
        "/api/v1/settings/shift-close", json={"time": None}, headers=auth_headers
    )
    assert off.json()["time"] is None


async def test_the_shift_closes_by_itself_at_the_set_time(app):
    from datetime import UTC, time, timedelta
    from zoneinfo import ZoneInfo

    from relay.infrastructure.shifts import close_when_due, current

    zone = ZoneInfo(app.state.settings.receipt_timezone)
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        opened = await current(session, zone, MAIN)  # opens at midnight
        midnight = opened.opened_at.astimezone(zone)
        at = time(0, 30)
        early = (midnight + timedelta(minutes=10)).astimezone(UTC)
        assert await close_when_due(session, zone, at, MAIN, early) is None
        late = (midnight + timedelta(minutes=45)).astimezone(UTC)
        closed, following = await close_when_due(session, zone, at, MAIN, late)
        assert closed.closed_at.astimezone(zone).strftime("%H:%M") == "00:30"
        assert closed.closed_by is None and "automatically" in closed.note
        assert following.number == closed.number + 1
        # Once closed for today, the next pass leaves the new shift alone.
        assert await close_when_due(session, zone, at, MAIN, late) is None


async def test_shift_numbers_run_on_into_the_next_day(app):
    from datetime import UTC, timedelta
    from zoneinfo import ZoneInfo

    from relay.infrastructure.shifts import close, current

    zone = ZoneInfo(app.state.settings.receipt_timezone)
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        first = await current(session, zone, MAIN)  # opens at midnight today
        tomorrow = first.opened_at.astimezone(zone) + timedelta(days=1, hours=9)
        closed, following = await close(
            session, None, None, zone, MAIN, at=tomorrow.astimezone(UTC)
        )
        assert following.day != closed.day
        assert following.number == closed.number + 1


async def test_shifts_for_a_range_of_days_come_newest_first(client, auth_headers, app):
    from datetime import UTC
    from zoneinfo import ZoneInfo

    from relay.infrastructure.shifts import close, current

    zone = ZoneInfo(app.state.settings.receipt_timezone)
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        first = await current(session, zone, MAIN)  # shift 1, today at midnight
        first.opened_at = first.opened_at - timedelta(days=2)
        first.day = first.day - timedelta(days=2)
        await session.flush()
        await close(
            session,
            None,
            None,
            zone,
            MAIN,
            at=(first.opened_at + timedelta(hours=8)).astimezone(UTC),
        )
        await session.commit()
        today = (await current(session, zone, MAIN)).opened_at.astimezone(zone).date()
    week = await client.get(
        "/api/v1/shifts",
        params={
            "date_from": (today - timedelta(days=6)).isoformat(),
            "date_to": today.isoformat(),
        },
        headers=auth_headers,
    )
    assert week.status_code == 200, week.text
    numbers = [item["number"] for item in week.json()["items"]]
    assert numbers == [2, 1] and week.json()["open"]["number"] == 2
    # A missing end, the wrong order or more than 62 days is refused.
    for params in (
        {"date_from": today.isoformat()},
        {
            "date_from": today.isoformat(),
            "date_to": (today - timedelta(days=1)).isoformat(),
        },
        {
            "date_from": (today - timedelta(days=62)).isoformat(),
            "date_to": today.isoformat(),
        },
    ):
        refused = await client.get(
            "/api/v1/shifts", params=params, headers=auth_headers
        )
        assert refused.status_code == 422, params


async def test_a_receipt_confirmed_after_its_shift_closed_corrects_it(
    client, auth_headers, app
):
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from relay.infrastructure.shift_corrections import check, record_close
    from relay.infrastructure.shifts import as_dict, close
    from tests.test_auto_confirm import _link_sms, _now, _read_and_confirm
    from tests.test_evidence_backend import run_receipt
    from tests.test_sms_verification import _send_sms

    zone = ZoneInfo(app.state.settings.receipt_timezone)
    candidate, _ = await run_receipt(client, auth_headers, app, "late-shift")
    bundle = await _link_sms(client, auth_headers, [candidate], "late-shift-phone")
    # The shift closes while its receipt still waits for the bank SMS.
    await _read_and_confirm(app, {"amount": "3000.00", "currency": "EGP"})
    async with app.state.database.session(DEFAULT_TENANT_ID) as session:
        closed, _ = await close(
            session, None, None, zone, MAIN, at=datetime.now(UTC) + timedelta(minutes=2)
        )
        shift_id, closed_id = str(closed.id), closed.id
    database, settings = app.state.database, app.state.settings
    assert await record_close(database, shift_id) == {"count": 0, "money": {}}
    assert await check(settings, database) == 0
    # The SMS comes later and confirms it: the closed shift is corrected once.
    body = "notice: You have received EGP 3,000.00 via InstaPay"
    await _send_sms(client, bundle, body, _now())
    await _read_and_confirm(app, {"amount": "3000.00", "currency": "EGP"})
    assert await check(settings, database) == 1
    assert await check(settings, database) == 0
    async with database.session(DEFAULT_TENANT_ID) as session:
        row = await session.get(ShiftRow, closed_id)
        adjusted = as_dict(row)["adjusted"]
        change = row.reported["corrections"][0]["change"]
    assert adjusted["before"] == {"count": 0, "money": {}}
    assert adjusted["after"] == {"count": 1, "money": {"EGP": "3000.00"}}
    assert change == {"count": 1, "money": {"EGP": "3000.00"}}
    listed = await client.get("/api/v1/shifts", headers=auth_headers)
    shown = next(i for i in listed.json()["items"] if i["id"] == shift_id)
    assert shown["adjusted"]["after"]["count"] == 1
