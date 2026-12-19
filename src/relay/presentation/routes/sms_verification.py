from datetime import date, datetime, time
from typing import Annotated, Any, Literal, cast
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from relay.application.operations import date_window
from relay.application.sms_verification import SmsVerificationService
from relay.domain.permissions import UNUSED_SMS_READERS, granted
from relay.domain.search import SearchField
from relay.domain.sms_verification import MAX_SMS_SOURCES, SmsDirection
from relay.infrastructure.config import Settings
from relay.infrastructure.connection_log import day_connection
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.sms_verification_repository import (
    build_sms_verification_service,
)
from relay.presentation.dependencies import (
    AuthenticatedUser,
    current_user,
    unit_of_work,
)

router = APIRouter(
    tags=["SMS verification"],
    dependencies=[Depends(current_user)],
)


def verification_service(
    request: Request, uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)]
) -> SmsVerificationService:
    return build_sms_verification_service(
        uow, cast(Settings, request.app.state.settings)
    )


Service = Annotated[SmsVerificationService, Depends(verification_service)]


class SourcesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sms_device_ids: list[UUID] = Field(max_length=MAX_SMS_SOURCES)
    direction: SmsDirection = SmsDirection.IN


class SourcesResponse(BaseModel):
    device_id: UUID
    sms_device_ids: list[UUID]
    direction: SmsDirection


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sms_event_id: UUID


class RunResponse(BaseModel):
    verified: int
    ambiguous: int
    waiting: int
    unmatched: int


@router.get("/devices/{device_id}/sms-sources", response_model=SourcesResponse)
async def get_sources(device_id: UUID, service: Service) -> SourcesResponse:
    sources, direction = await service.sources(device_id)
    return SourcesResponse(
        device_id=device_id, sms_device_ids=sources, direction=direction
    )


@router.put("/devices/{device_id}/sms-sources", response_model=SourcesResponse)
async def set_sources(
    device_id: UUID, body: SourcesRequest, service: Service, user: AuthenticatedUser
) -> SourcesResponse:
    sources, direction = await service.set_sources(
        device_id, body.sms_device_ids, user.id, body.direction
    )
    return SourcesResponse(
        device_id=device_id, sms_device_ids=sources, direction=direction
    )


@router.post("/verification/sms/run", response_model=RunResponse)
async def run(service: Service) -> RunResponse:
    return RunResponse(**await service.run())


@router.post("/receipts/{candidate_id}/sms-check")
async def check_now(candidate_id: UUID, request: Request) -> dict[str, int]:
    """Re-check for a receipt in Review: the same check as every minute (a
    bank SMS with its amount on its day confirms it), run on it now."""
    from relay.infrastructure.cli import auto_confirm

    state = request.app.state
    return await auto_confirm(
        state.database,
        state.object_storage,
        cast(Settings, state.settings),
        only=candidate_id,
    )


@router.get("/receipts/{candidate_id}/sms-verification")
async def detail(
    candidate_id: UUID, service: Service, user: AuthenticatedUser
) -> dict[str, Any]:
    found = await service.detail(candidate_id)
    if not UNUSED_SMS_READERS & granted(user.role, user.permissions):
        # The free bank SMS to pick from are for those who match or bring
        # back receipts, as on .../unused-sms.
        found["options"] = []
    return found


@router.put("/receipts/{candidate_id}/sms-verification")
async def confirm(
    candidate_id: UUID, body: ConfirmRequest, service: Service, user: AuthenticatedUser
) -> dict[str, Any]:
    return await service.confirm(candidate_id, body.sms_event_id, user.id)


@router.delete("/receipts/{candidate_id}/sms-verification")
async def clear(candidate_id: UUID, service: Service) -> dict[str, Any]:
    return await service.clear(candidate_id)


@router.get("/bank-sms/connection")
async def bank_sms_connection(
    device_id: UUID,
    request: Request,
    uow: Annotated[SqlUnitOfWork, Depends(unit_of_work)],
    day: date | None = None,
) -> dict[str, Any]:
    """One phone's disconnections on one day (today by default) in the
    receipts' local time zone, for the bank SMS page's popup."""
    zone = ZoneInfo(cast(Settings, request.app.state.settings).receipt_timezone)
    now = datetime.now(zone)
    return await day_connection(uow.session, device_id, day or now.date(), zone, now)


@router.get("/bank-sms")
async def bank_sms(
    service: Service,
    request: Request,
    date_from: date | None = None,
    date_to: date | None = None,
    time_from: time | None = None,
    time_to: time | None = None,
    device_id: UUID | None = None,
    status: Literal["MATCHED", "UNUSED", "NO_AMOUNT"] | None = None,
    search: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    search_field: SearchField = "all",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> dict[str, Any]:
    """Bank SMS by arrival time in the receipts' local time zone (today by
    default), with whether each one confirmed a receipt."""
    settings = cast(Settings, request.app.state.settings)
    zone = ZoneInfo(settings.receipt_timezone)
    today = datetime.now(zone).date()
    window = date_window(
        date_from or today,
        date_to or date_from or today,
        zone=zone,
        time_from=time_from,
        time_to=time_to,
    )
    return await service.bank_sms(
        window.start,
        window.end_exclusive,
        device_id=device_id,
        status=status,
        search=search,
        search_field=search_field,
        limit=limit,
        offset=offset,
    )
