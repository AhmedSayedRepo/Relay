"""A company's bank accounts: each has its bank SMS phones and serves all
branches or the branches listed. Listed for everyone; added and changed by
an admin (writes outside the permission rules are admin-only)."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from relay.infrastructure.models import BankAccountBranchRow, BankAccountRow, DeviceRow
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.tenancy import BranchRow
from relay.presentation.dependencies import current_user, unit_of_work
from relay.presentation.schemas import InputModel

router = APIRouter(
    prefix="/bank-accounts",
    tags=["Bank accounts"],
    dependencies=[Depends(current_user)],
)
Uow = Annotated[SqlUnitOfWork, Depends(unit_of_work)]
MAX_LISTED = 50


class AccountDevice(BaseModel):
    id: UUID
    name: str


class BankAccountResponse(BaseModel):
    id: UUID
    name: str
    active: bool
    all_branches: bool
    branch_ids: list[UUID]
    devices: list[AccountDevice]


class BankAccountList(BaseModel):
    items: list[BankAccountResponse]


class BankAccountCreate(InputModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    all_branches: bool = True
    branch_ids: Annotated[list[UUID], Field(max_length=MAX_LISTED)] = []
    device_ids: Annotated[list[UUID], Field(max_length=MAX_LISTED)] = []


class BankAccountUpdate(InputModel):
    name: Annotated[str | None, Field(min_length=1, max_length=120)] = None
    all_branches: bool | None = None
    branch_ids: Annotated[list[UUID] | None, Field(max_length=MAX_LISTED)] = None
    device_ids: Annotated[list[UUID] | None, Field(max_length=MAX_LISTED)] = None
    active: bool | None = None


async def _responses(
    uow: SqlUnitOfWork, only: UUID | None = None
) -> list[BankAccountResponse]:
    query = select(BankAccountRow).order_by(
        BankAccountRow.created_at, BankAccountRow.id
    )
    if only is not None:
        query = query.where(BankAccountRow.id == only)
    accounts = list(await uow.session.scalars(query))
    ids = [row.id for row in accounts]
    branches: dict[UUID, list[UUID]] = {}
    phones: dict[UUID, list[AccountDevice]] = {}
    if ids:
        for account, branch in await uow.session.execute(
            select(BankAccountBranchRow.account_id, BankAccountBranchRow.branch_id)
            .where(BankAccountBranchRow.account_id.in_(ids))
            .order_by(BankAccountBranchRow.branch_id)
        ):
            branches.setdefault(account, []).append(branch)
        for device in await uow.session.scalars(
            select(DeviceRow)
            .where(DeviceRow.bank_account_id.in_(ids), DeviceRow.deleted_at.is_(None))
            .order_by(DeviceRow.created_at, DeviceRow.id)
        ):
            phones.setdefault(device.bank_account_id, []).append(  # type: ignore[arg-type]
                AccountDevice(id=device.id, name=device.name)
            )
    return [
        BankAccountResponse(
            id=row.id,
            name=row.name,
            active=row.active,
            all_branches=row.all_branches,
            branch_ids=branches.get(row.id, []),
            devices=phones.get(row.id, []),
        )
        for row in accounts
    ]


async def _check(
    uow: SqlUnitOfWork, branch_ids: list[UUID], device_ids: list[UUID]
) -> None:
    for branch in set(branch_ids):
        if await uow.session.get(BranchRow, branch) is None:  # this company's only
            raise HTTPException(404, "Branch not found.")
    for device in set(device_ids):
        row = await uow.session.get(DeviceRow, device)
        if row is None or row.deleted_at is not None:
            raise HTTPException(404, "Phone not found.")


async def _apply(
    uow: SqlUnitOfWork,
    account: BankAccountRow,
    branch_ids: list[UUID] | None,
    device_ids: list[UUID] | None,
) -> None:
    if branch_ids is not None:
        await uow.session.execute(
            delete(BankAccountBranchRow).where(
                BankAccountBranchRow.account_id == account.id
            )
        )
        for branch in dict.fromkeys(branch_ids):
            uow.session.add(
                BankAccountBranchRow(account_id=account.id, branch_id=branch)
            )
    if device_ids is not None:
        chosen = set(device_ids)
        for device in await uow.session.scalars(
            select(DeviceRow).where(DeviceRow.bank_account_id == account.id)
        ):
            if device.id not in chosen:
                device.bank_account_id = None
        for device_id in chosen:
            phone = await uow.session.get(DeviceRow, device_id)
            if phone is not None:
                phone.bank_account_id = account.id  # moves it from another account


def _needs_branches(all_branches: bool, branch_ids: list[UUID]) -> None:
    if not all_branches and not branch_ids:
        raise HTTPException(422, "Choose the branches this account serves.")


@router.get("", response_model=BankAccountList)
async def list_accounts(uow: Uow) -> BankAccountList:
    return BankAccountList(items=await _responses(uow))


@router.post("", response_model=BankAccountResponse, status_code=201)
async def add_account(body: BankAccountCreate, uow: Uow) -> BankAccountResponse:
    _needs_branches(body.all_branches, body.branch_ids)
    await _check(uow, body.branch_ids, body.device_ids)
    account = BankAccountRow(
        id=uuid4(),
        name=body.name.strip(),
        all_branches=body.all_branches,
        active=True,
        created_at=datetime.now(UTC),
    )
    uow.session.add(account)
    await uow.session.flush()
    await _apply(
        uow, account, [] if body.all_branches else body.branch_ids, body.device_ids
    )
    await uow.session.commit()
    return (await _responses(uow, account.id))[0]


@router.patch("/{account_id}", response_model=BankAccountResponse)
async def update_account(
    account_id: UUID, body: BankAccountUpdate, uow: Uow
) -> BankAccountResponse:
    account = await uow.session.get(BankAccountRow, account_id)
    if account is None:
        raise HTTPException(404, "Bank account not found.")
    await _check(uow, body.branch_ids or [], body.device_ids or [])
    all_branches = (
        account.all_branches if body.all_branches is None else body.all_branches
    )
    branch_ids = body.branch_ids
    if not all_branches:
        current = branch_ids
        if current is None:
            current = list(
                await uow.session.scalars(
                    select(BankAccountBranchRow.branch_id).where(
                        BankAccountBranchRow.account_id == account.id
                    )
                )
            )
        _needs_branches(all_branches, current)
    elif body.all_branches is True:
        branch_ids = []  # all branches: the list no longer applies
    if body.name is not None:
        account.name = body.name.strip()
    account.all_branches = all_branches
    if body.active is not None:
        account.active = body.active
    await _apply(uow, account, branch_ids, body.device_ids)
    await uow.session.commit()
    return (await _responses(uow, account.id))[0]
