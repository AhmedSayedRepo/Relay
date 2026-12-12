"""A company's branches: listed for everyone (the portal's branch picker),
added and changed by an admin (writes outside the permission rules are
admin-only)."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from relay.infrastructure.billing import check_limit
from relay.infrastructure.models import DeviceRow
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.tenancy import BranchRow, branches_of, current_tenant
from relay.presentation.dependencies import current_user, unit_of_work
from relay.presentation.schemas import InputModel

router = APIRouter(
    prefix="/branches", tags=["Branches"], dependencies=[Depends(current_user)]
)
Uow = Annotated[SqlUnitOfWork, Depends(unit_of_work)]
_TIME = r"^([01]\d|2[0-3]):[0-5]\d$"


class BranchResponse(BaseModel):
    id: UUID
    name: str
    name_ar: str | None
    active: bool
    device_count: int
    # The automatic shift close: local "HH:MM" (kept when switched off).
    close_at: str | None
    close_on: bool


class BranchListResponse(BaseModel):
    items: list[BranchResponse]


class BranchCreate(InputModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    name_ar: Annotated[str | None, Field(max_length=120)] = None


class BranchUpdate(InputModel):
    name: Annotated[str | None, Field(min_length=1, max_length=120)] = None
    name_ar: Annotated[str | None, Field(max_length=120)] = None
    active: bool | None = None
    close_at: Annotated[str | None, Field(pattern=_TIME)] = None
    close_on: bool | None = None


async def _device_counts(uow: SqlUnitOfWork) -> dict[UUID, int]:
    rows = await uow.session.execute(
        select(DeviceRow.branch_id, func.count()).group_by(DeviceRow.branch_id)
    )
    return {branch: int(count) for branch, count in rows.all()}


def _response(row: BranchRow, counts: dict[UUID, int]) -> BranchResponse:
    return BranchResponse(
        id=row.id,
        name=row.name,
        name_ar=row.name_ar,
        active=row.active,
        device_count=counts.get(row.id, 0),
        close_at=row.close_at,
        close_on=bool(row.close_on and row.close_at),
    )


@router.get("", response_model=BranchListResponse)
async def list_branches(uow: Uow) -> BranchListResponse:
    counts = await _device_counts(uow)
    rows = await branches_of(uow.session)
    return BranchListResponse(items=[_response(row, counts) for row in rows])


@router.post("", response_model=BranchResponse, status_code=201)
async def add_branch(body: BranchCreate, uow: Uow) -> BranchResponse:
    await check_limit(uow.session, current_tenant(uow.session), "branches")
    row = BranchRow(
        id=uuid4(),
        tenant_id=current_tenant(uow.session),
        name=body.name.strip(),
        name_ar=(body.name_ar or "").strip() or None,
        timezone="Africa/Cairo",
        active=True,
        close_on=False,
        created_at=datetime.now(UTC),
    )
    uow.session.add(row)
    await uow.session.commit()
    return _response(row, {})


@router.patch("/{branch_id}", response_model=BranchResponse)
async def update_branch(
    branch_id: UUID, body: BranchUpdate, uow: Uow
) -> BranchResponse:
    row = await uow.session.get(BranchRow, branch_id)
    if row is None:
        raise HTTPException(404, "Branch not found.")
    sent = body.model_fields_set
    if body.name is not None:
        row.name = body.name.strip()
    if "name_ar" in sent:
        row.name_ar = (body.name_ar or "").strip() or None
    if body.active is False and row.active:
        others = [
            b for b in await branches_of(uow.session) if b.active and b.id != row.id
        ]
        if not others:
            raise HTTPException(409, "A company keeps at least one active branch.")
        if (await _device_counts(uow)).get(row.id):
            raise HTTPException(
                409, "Move this branch's phones to another branch first."
            )
    if body.active and not row.active:
        # Bringing a branch back counts against the plan like adding one.
        await check_limit(uow.session, current_tenant(uow.session), "branches")
    if body.active is not None:
        row.active = body.active
    if "close_at" in sent:
        row.close_at = body.close_at
    if body.close_on is not None:
        row.close_on = body.close_on
    await uow.session.commit()
    return _response(row, await _device_counts(uow))
