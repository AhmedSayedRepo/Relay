"""The bank SMS page's popup reads a phone's connection log for one day."""

from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from httpx import AsyncClient
from sqlalchemy import delete, update

from relay.infrastructure.agent_models import DeviceContactRow
from tests.test_agent import provision
from tests.test_tenancy import _other_company
from tests.test_users import _add, _headers

ZONE = ZoneInfo("Africa/Cairo")


async def _sms_phone(client: AsyncClient, auth_headers: dict[str, str], name: str):
    device, _ = await provision(client, auth_headers, external_id=name)
    update = await client.put(
        f"/api/v1/devices/{device['id']}/configuration",
        headers=auth_headers,
        json={
            "expected_version": 1,
            "schema_version": 1,
            "settings": {"collectors": {"sms": {"enabled": True, "rules": []}}},
        },
    )
    assert update.status_code == 200, update.text
    return device


async def _contacts(app: Any, device_id: str, moments: list[datetime]) -> None:
    async with app.state.database.session() as session:
        # Enrolling the phone left real contacts: the log is only these.
        await session.execute(
            delete(DeviceContactRow).where(
                DeviceContactRow.device_id == UUID(device_id)
            )
        )
        for at in moments:
            session.add(
                DeviceContactRow(
                    id=uuid4(),
                    device_id=UUID(device_id),
                    at=at,
                    kind="request",
                    delete_after=at + timedelta(days=30),
                )
            )
        await session.commit()


def _local(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZONE)


async def test_connection_log_lists_the_days_gaps(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    device = await _sms_phone(client, auth_headers, "conn-gaps")
    day = (datetime.now(ZONE) - timedelta(days=3)).date()
    await _contacts(
        app,
        device["id"],
        [_local(day, 9), _local(day, 9, 15), _local(day, 12)],
    )
    response = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": device["id"], "day": day.isoformat()},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["device_id"] == device["id"]
    assert body["day"] == day.isoformat()
    assert body["sms_phone"] is True
    assert body["threshold_minutes"] == 30
    assert body["contacts"] == 3
    assert datetime.fromisoformat(body["first_at"]) == _local(day, 9)
    assert datetime.fromisoformat(body["last_at"]) == _local(day, 12)
    # The full list: the silence between contacts, then the phone never came
    # back, so the last contact starts a silence that is still going on.
    first, trailing = body["gaps"]
    assert datetime.fromisoformat(first["from"]) == _local(day, 9, 15)
    assert datetime.fromisoformat(first["to"]) == _local(day, 12)
    assert first["minutes"] == 165 and first["open"] is False
    assert first["cause"] == "unknown" and first["fixes"] == []
    assert datetime.fromisoformat(trailing["from"]) == _local(day, 12)
    assert trailing["open"] is True and trailing["cause"] == "unknown"
    assert datetime.fromisoformat(trailing["to"]) > _local(day + timedelta(days=1), 0)


async def test_an_overnight_gap_has_its_real_end_and_cause_on_both_days(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    device = await _sms_phone(client, auth_headers, "conn-overnight")
    day = (datetime.now(ZONE) - timedelta(days=4)).date()
    before = day - timedelta(days=1)
    report = {
        "boot_at": _local(before, 20).isoformat(),
        "exits": [{"at": _local(day, 6, 50).isoformat(), "reason": "battery_saving"}],
    }
    await _contacts(
        app,
        device["id"],
        [
            _local(before, 22, 50),
            _local(before, 23),
            _local(day, 7),
            _local(day, 7, 10),
        ],
    )
    async with app.state.database.session() as session:
        await session.execute(
            update(DeviceContactRow)
            .where(
                DeviceContactRow.device_id == UUID(device["id"]),
                DeviceContactRow.at == _local(day, 7),
            )
            .values(kind="heartbeat", report=report)
        )
        await session.commit()
    for which in (before, day):
        response = await client.get(
            "/api/v1/bank-sms/connection",
            params={"device_id": device["id"], "day": which.isoformat()},
            headers=auth_headers,
        )
        gaps = [g for g in response.json()["gaps"] if not g["open"]]
        assert len(gaps) == 1, response.json()
        gap = gaps[0]
        assert datetime.fromisoformat(gap["from"]) == _local(before, 23)
        assert datetime.fromisoformat(gap["to"]) == _local(day, 7)
        assert gap["cause"] == "app_killed", gap
    first = (
        await client.get(
            "/api/v1/bank-sms/connection",
            params={"device_id": device["id"], "day": before.isoformat()},
            headers=auth_headers,
        )
    ).json()
    assert [g["open"] for g in first["gaps"]] == [False]


async def test_connection_log_needs_the_bank_sms_page(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    device = await _sms_phone(client, auth_headers, "conn-perm")
    viewer = await _add(client, auth_headers, "cashier-conn@example.com", "VIEWER")
    response = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": device["id"]},
        headers=_headers(app, viewer["id"]),
    )
    assert response.status_code == 403


async def test_unknown_device_is_404(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    response = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": str(uuid4())},
        headers=auth_headers,
    )
    assert response.status_code == 404


async def test_another_companys_device_is_404(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    device = await _sms_phone(client, auth_headers, "conn-other")
    _, other_headers = await _other_company(app)
    response = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": device["id"]},
        headers=other_headers,
    )
    assert response.status_code == 404


async def test_a_day_with_no_rows_is_empty_not_an_error(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    device = await _sms_phone(client, auth_headers, "conn-empty")
    old = (datetime.now(ZONE) - timedelta(days=40)).date()
    response = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": device["id"], "day": old.isoformat()},
        headers=auth_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["contacts"] == 0
    assert body["first_at"] is None and body["last_at"] is None
    assert body["gaps"] == []


async def test_a_future_day_is_empty(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    device = await _sms_phone(client, auth_headers, "conn-future")
    future = (datetime.now(ZONE) + timedelta(days=5)).date()
    response = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": device["id"], "day": future.isoformat()},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.json()["gaps"] == [] and response.json()["contacts"] == 0


async def test_bad_input_is_refused_not_a_500(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    device = await _sms_phone(client, auth_headers, "conn-bad")
    bad_day = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": device["id"], "day": "yesterday"},
        headers=auth_headers,
    )
    bad_id = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": "not-a-uuid"},
        headers=auth_headers,
    )
    assert bad_day.status_code == 422 and bad_id.status_code == 422


async def test_a_phone_without_sms_uses_the_hour_threshold(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    device, _ = await provision(client, auth_headers, external_id="conn-plain")
    day = (datetime.now(ZONE) - timedelta(days=2)).date()
    await _contacts(app, device["id"], [_local(day, 10), _local(day, 10, 45)])
    response = await client.get(
        "/api/v1/bank-sms/connection",
        params={"device_id": device["id"], "day": day.isoformat()},
        headers=auth_headers,
    )
    body = response.json()
    assert body["sms_phone"] is False and body["threshold_minutes"] == 60
    assert not [gap for gap in body["gaps"] if gap["minutes"] == 45]


async def test_the_response_says_when_the_phones_log_starts(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    device = await _sms_phone(client, auth_headers, "conn-starts")
    day = (datetime.now(ZONE) - timedelta(days=3)).date()
    url = "/api/v1/bank-sms/connection"
    await _contacts(app, device["id"], [])
    empty = await client.get(
        url,
        params={"device_id": device["id"], "day": day.isoformat()},
        headers=auth_headers,
    )
    assert empty.json()["log_starts"] is None
    first = _local(day - timedelta(days=1), 13, 5)
    await _contacts(app, device["id"], [_local(day, 9), first])
    found = await client.get(
        url,
        params={"device_id": device["id"], "day": day.isoformat()},
        headers=auth_headers,
    )
    assert datetime.fromisoformat(found.json()["log_starts"]) == first
