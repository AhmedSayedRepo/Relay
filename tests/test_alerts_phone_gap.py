"""Every phone disconnection during working hours gives one warning, with a
phone fix only when the phone's own report confirms it."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from httpx import AsyncClient
from sqlalchemy import delete

from relay.infrastructure.agent_models import DeviceContactRow
from relay.infrastructure.alerts import current_alerts, describe, render_email
from tests.test_events import provision
from tests.test_sms_verification import _send_sms

ZONE = ZoneInfo("Africa/Cairo")


def at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=ZONE)


async def _phone(
    client: AsyncClient,
    auth_headers: dict[str, str],
    app: Any,
    name: str,
    contacts: list[tuple[datetime, dict[str, Any] | None]],
) -> str:
    """A bank SMS phone (it has sent an SMS) with exactly these contacts."""
    device, bundle = await provision(client, auth_headers, name)
    await _send_sms(client, bundle, "notice: hello", at(19, 10))
    async with app.state.database.session() as session:
        await session.execute(
            delete(DeviceContactRow).where(
                DeviceContactRow.device_id == UUID(device["id"])
            )
        )
        for moment, report in contacts:
            session.add(
                DeviceContactRow(
                    id=uuid4(),
                    device_id=UUID(device["id"]),
                    at=moment,
                    kind="heartbeat" if report else "request",
                    report=report,
                    delete_after=moment + timedelta(days=30),
                )
            )
        await session.commit()
    return device["id"]


async def _gaps(app: Any, now: datetime) -> list[dict[str, Any]]:
    async with app.state.database.session() as session:
        found = await current_alerts(session, app.state.settings, now)
    return [alert for alert in found if alert["kind"] == "phone_gap"]


def _minutes(start: datetime, end: datetime, step: int = 10):
    moment = start
    while moment <= end:
        yield moment
        moment += timedelta(minutes=step)


async def test_a_phone_back_after_silence_is_one_warning_with_confirmed_fix(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    report = {
        "boot_at": at(19, 8).isoformat(),
        "exits": [{"at": at(19, 11, 40).isoformat(), "reason": "battery_saving"}],
        "battery_unrestricted": False,
    }
    contacts = [(moment, None) for moment in _minutes(at(19, 9), at(19, 11, 30))]
    contacts.append((at(19, 15, 34), report))
    device_id = await _phone(client, auth_headers, app, "gap-a", contacts)
    found = await _gaps(app, at(19, 16))
    assert len(found) == 1
    alert = found[0]
    start = at(19, 11, 30).astimezone(UTC)
    assert alert["key"] == f"phone_gap:{device_id}:{start.isoformat()}"
    assert datetime.fromisoformat(alert["since"]) == at(19, 11, 30)
    assert datetime.fromisoformat(alert["until"]) == at(19, 15, 34)
    assert alert["cause"] == "app_killed"
    assert [fix["cause"] for fix in alert["fixes"]] == ["battery_optimized"]
    # Listed until the end of its local day, however late.
    assert len(await _gaps(app, at(19, 23, 30))) == 1
    # The next day: gone.
    assert await _gaps(app, at(20, 0, 30)) == []


async def test_only_the_part_inside_working_hours_counts(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    # Off 23:30 yesterday to 09:10: 10 minutes inside working hours.
    short = [(at(18, 23, 30), None), (at(19, 9, 10), None)]
    await _phone(client, auth_headers, app, "gap-short", short)
    assert await _gaps(app, at(19, 9, 20)) == []
    # To 09:40: 40 minutes inside, clipped to start at 09:00.
    long = [(at(18, 23, 30), None), (at(19, 9, 40), None)]
    await _phone(client, auth_headers, app, "gap-long", long)
    found = await _gaps(app, at(19, 9, 50))
    assert len(found) == 1
    assert datetime.fromisoformat(found[0]["since"]) == at(19, 9)
    assert datetime.fromisoformat(found[0]["until"]) == at(19, 9, 40)
    # Keyed by the whole gap's start, not the clipped one.
    assert found[0]["key"].endswith(at(18, 23, 30).astimezone(UTC).isoformat())


async def test_a_gap_across_midnight_counts_its_evening_part(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    # Off 20:00 yesterday to 08:00: nothing inside working hours this morning,
    # but three hours of yesterday evening.
    contacts = [(at(18, 20), None), (at(19, 8), None)]
    device_id = await _phone(client, auth_headers, app, "gap-night", contacts)
    found = await _gaps(app, at(19, 8, 30))
    assert len(found) == 1
    assert datetime.fromisoformat(found[0]["since"]) == at(18, 20)
    assert datetime.fromisoformat(found[0]["until"]) == at(18, 23)
    start = at(18, 20).astimezone(UTC)
    assert found[0]["key"] == f"phone_gap:{device_id}:{start.isoformat()}"


async def test_a_silence_still_going_on_is_not_a_phone_gap(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    await _phone(client, auth_headers, app, "gap-open", [(at(19, 10), None)])
    assert await _gaps(app, at(19, 14)) == []


async def test_a_phone_with_no_contacts_at_all_is_not_a_phone_gap(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    await _phone(client, auth_headers, app, "gap-none", [])
    assert await _gaps(app, at(19, 14)) == []


def _alert(**more: Any) -> dict[str, Any]:
    return {
        "key": "phone_gap:1:x",
        "kind": "phone_gap",
        "device": "Bank phone",
        "since": at(19, 11, 30).isoformat(),
        "until": at(19, 15, 34).isoformat(),
        "cause": "app_killed",
        "detail": None,
        "fixes": [],
    } | more


def test_the_line_names_the_phone_the_times_and_the_confirmed_fix() -> None:
    from relay.domain.phone_fixes import confirmed_fixes

    fix = confirmed_fixes({"battery_unrestricted": False})[0]
    line = describe(
        _alert(fixes=[{"cause": fix.cause, "en": fix.en, "ar": fix.ar}]), ZONE
    )
    assert "Bank phone" in line and "11:30" in line and "15:34" in line
    assert fix.en in line


def test_no_fix_text_when_the_report_confirms_none() -> None:
    line = describe(_alert(cause="no_internet"), ZONE)
    assert "Bank phone" in line and "On the phone" not in line


def test_the_email_names_the_phone() -> None:
    html = render_email([_alert()], ZONE, at(19, 16))
    assert "Bank phone" in html
