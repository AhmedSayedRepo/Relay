from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel

from relay.application.devices import CreateDevice, DeviceService, UpdateDevice
from relay.application.errors import NotFound
from relay.domain.devices import DeviceStatus
from relay.infrastructure.billing import check_limit
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.tenancy import BranchRow, current_tenant
from relay.presentation.dependencies import current_user, device_service
from relay.presentation.schemas import (
    DeviceCreateRequest,
    DeviceListResponse,
    DeviceResponse,
    DeviceUpdateRequest,
)

router = APIRouter(
    prefix="/devices", tags=["Devices"], dependencies=[Depends(current_user)]
)
Service = Annotated[DeviceService, Depends(device_service)]


async def _active_branch(service: DeviceService, branch_id: UUID | None) -> None:
    """A phone goes only to an active branch of this company."""
    if branch_id is None:
        return
    session = cast(SqlUnitOfWork, service.uow).session
    row = await session.get(BranchRow, branch_id)  # this company's only
    if row is None or not row.active:
        raise NotFound("Branch not found.")


@router.post("", response_model=DeviceResponse, status_code=201)
async def create_device(
    body: DeviceCreateRequest, service: Service, response: Response
) -> DeviceResponse:
    await _active_branch(service, body.branch_id)
    session = cast(SqlUnitOfWork, service.uow).session
    await check_limit(session, current_tenant(session), "devices")
    device = await service.create(CreateDevice(**body.model_dump()))
    response.headers["Location"] = f"/api/v1/devices/{device.id}"
    return DeviceResponse.model_validate(device)


@router.get("", response_model=DeviceListResponse)
async def list_devices(
    service: Service,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> DeviceListResponse:
    devices = await service.list(limit=limit, offset=offset)
    return DeviceListResponse(
        items=[DeviceResponse.model_validate(d) for d in devices],
        limit=limit,
        offset=offset,
    )


@router.get("/{device_id}", response_model=DeviceResponse)
async def get_device(device_id: UUID, service: Service) -> DeviceResponse:
    return DeviceResponse.model_validate(await service.get(device_id))


class DeviceDeleteResponse(BaseModel):
    removed: bool  # False: hidden, because its receipts and SMS are kept


@router.delete("/{device_id}", response_model=DeviceDeleteResponse)
async def delete_device(device_id: UUID, service: Service) -> DeviceDeleteResponse:
    return DeviceDeleteResponse(removed=await service.delete(device_id))


@router.patch("/{device_id}", response_model=DeviceResponse)
async def update_device(
    device_id: UUID, body: DeviceUpdateRequest, service: Service
) -> DeviceResponse:
    await _active_branch(service, body.branch_id)
    if body.status is not None and body.status != DeviceStatus.DISABLED:
        current = await service.get(device_id)
        if current.status == DeviceStatus.DISABLED:
            # Turning a phone back on counts against the plan like adding one.
            session = cast(SqlUnitOfWork, service.uow).session
            await check_limit(session, current_tenant(session), "devices")
    command = UpdateDevice(
        name=body.name,
        status=body.status,
        app_version=body.app_version,
        app_version_supplied="app_version" in body.model_fields_set,
        branch_id=body.branch_id,
    )
    return DeviceResponse.model_validate(await service.update(device_id, command))
