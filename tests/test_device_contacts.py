"""Every phone contact with the server is kept for 30 days (the connection
log behind the bank SMS page's popup)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from httpx import AsyncClient
from sqlalchemy import select

from relay.infrastructure.agent_models import DeviceContactRow
from relay.infrastructure.models import DeviceRow
from tests.test_agent import agent_headers, provision


async def _rows(app: Any, device_id: str) -> list[SimpleNamespace]:
    async with app.state.database.session() as session:
        found = await session.scalars(
            select(DeviceContactRow)
            .where(DeviceContactRow.device_id == UUID(device_id))
            .order_by(DeviceContactRow.at, DeviceContactRow.kind)
        )
        return [
            SimpleNamespace(
                at=aware(row.at),
                kind=row.kind,
                report=row.report,
                delete_after=aware(row.delete_after),
            )
            for row in found
        ]


def aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def _heartbeat(
    client: AsyncClient, headers: dict[str, str], health: dict
) -> None:
    response = await client.post(
        "/api/v1/device/heartbeat",
        headers=headers,
        json={"app_version": "1.0.8", "current_config_version": 1, "health": health},
    )
    assert response.status_code == 200, response.text


async def test_a_heartbeat_is_stored_with_its_report(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    device, bundle = await provision(client, auth_headers, external_id="contacts-hb")
    headers = agent_headers(bundle)
    await client.get("/api/v1/device/configuration", headers=headers)
    await _heartbeat(client, headers, {"battery_percent": 80, "charging": True})
    beats = [row for row in await _rows(app, device["id"]) if row.kind == "heartbeat"]
    assert len(beats) == 1
    assert beats[0].report is not None and beats[0].report["battery_percent"] == 80
    assert "gap" not in beats[0].report
    assert beats[0].delete_after - beats[0].at == timedelta(days=30)


async def test_requests_are_coalesced_to_one_a_minute(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    device, bundle = await provision(client, auth_headers, external_id="contacts-rq")
    headers = agent_headers(bundle)
    await client.get("/api/v1/device/configuration", headers=headers)
    before = [row for row in await _rows(app, device["id"]) if row.kind == "request"]
    await client.get("/api/v1/device/configuration", headers=headers)
    after = [row for row in await _rows(app, device["id"]) if row.kind == "request"]
    assert len(after) == len(before) >= 1
    async with app.state.database.session() as session:
        row = await session.get(DeviceRow, UUID(device["id"]))
        row.last_seen_at = datetime.now(UTC) - timedelta(minutes=2)
        await session.commit()
    await client.get("/api/v1/device/configuration", headers=headers)
    later = [row for row in await _rows(app, device["id"]) if row.kind == "request"]
    assert len(later) == len(before) + 1


async def test_contacts_expire_after_30_days(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    from relay.application.events import EventService
    from relay.infrastructure.repositories import SqlUnitOfWork

    device, bundle = await provision(client, auth_headers, external_id="contacts-old")
    await client.get("/api/v1/device/configuration", headers=agent_headers(bundle))
    old = datetime.now(UTC) - timedelta(days=31)
    async with app.state.database.session() as session:
        session.add(
            DeviceContactRow(
                id=uuid4(),
                device_id=UUID(device["id"]),
                at=old,
                kind="request",
                delete_after=old + timedelta(days=30),
            )
        )
        await session.commit()
    assert len(await _rows(app, device["id"])) == 2
    async with app.state.database.session() as session:
        await EventService(SqlUnitOfWork(session)).purge_expired()
    rows = await _rows(app, device["id"])
    assert len(rows) == 1 and rows[0].at > old + timedelta(days=1)
