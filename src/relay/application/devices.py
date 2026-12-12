from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from relay.application.agent_ports import AgentUnitOfWork
from relay.application.errors import Conflict, NotFound
from relay.domain.devices import Device, DeviceStatus


@dataclass(frozen=True, slots=True)
class CreateDevice:
    external_device_id: str
    name: str
    platform: str
    app_version: str | None = None
    status: DeviceStatus = DeviceStatus.PENDING
    branch_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class UpdateDevice:
    name: str | None = None
    status: DeviceStatus | None = None
    app_version: str | None = None
    app_version_supplied: bool = False
    branch_id: UUID | None = None  # move the phone; its past receipts stay


class DeviceService:
    def __init__(self, uow: AgentUnitOfWork) -> None:
        self.uow = uow

    async def delete(self, device_id: UUID) -> bool:
        device = await self.get(device_id)
        # A phone in use must be disabled first; one never linked (or not
        # linked since it was turned back on) can go straight away.
        if device.status == DeviceStatus.ACTIVE:
            raise Conflict("Disable the device before deleting it.")
        # An enrollment code or link given out earlier must not bring a
        # deleted (hidden) phone back to life.
        await self.uow.agents.revoke(device.id, datetime.now(UTC))
        removed = await self.uow.devices.remove(device.id)
        await self.uow.commit()
        return removed

    async def _unique_name(self, name: str, exclude: UUID | None = None) -> None:
        # One active record per phone: a second device with the same name is
        # almost always the same phone added twice.
        if await self.uow.devices.name_in_use(name, exclude):
            raise Conflict("A device with this name already exists.")

    async def create(self, command: CreateDevice) -> Device:
        await self._unique_name(command.name)
        now = datetime.now(UTC)
        device = Device(
            id=uuid4(),
            external_device_id=command.external_device_id,
            name=command.name,
            platform=command.platform,
            app_version=command.app_version,
            status=command.status,
            created_at=now,
            updated_at=now,
            branch_id=command.branch_id,
        )
        await self.uow.devices.add(device)
        await self.uow.commit()
        # As stored: its branch is given when the request names none.
        return await self.uow.devices.get(device.id) or device

    async def get(self, device_id: UUID) -> Device:
        device = await self.uow.devices.get(device_id)
        if device is None:
            raise NotFound("Device not found.")
        return device

    async def list(self, *, limit: int, offset: int) -> list[Device]:
        return await self.uow.devices.list(limit=limit, offset=offset)

    async def update(self, device_id: UUID, command: UpdateDevice) -> Device:
        # Serialize read-modify-write on PostgreSQL so disjoint PATCHes are retained.
        device = await self.uow.devices.get(device_id, for_update=True)
        if device is None:
            raise NotFound("Device not found.")
        reactivating = (
            device.status == DeviceStatus.DISABLED
            and command.status not in (None, DeviceStatus.DISABLED)
        )
        if command.name is not None or reactivating:
            if (command.status or device.status) != DeviceStatus.DISABLED:
                await self._unique_name(command.name or device.name, device.id)
        updated = replace(
            device,
            name=command.name if command.name is not None else device.name,
            status=command.status if command.status is not None else device.status,
            app_version=(
                command.app_version
                if command.app_version_supplied
                else device.app_version
            ),
            updated_at=datetime.now(UTC),
            branch_id=command.branch_id or device.branch_id,
        )
        if updated.status == DeviceStatus.DISABLED:
            await self.uow.agents.revoke(updated.id, updated.updated_at)
        await self.uow.devices.save(updated)
        await self.uow.commit()
        return updated
