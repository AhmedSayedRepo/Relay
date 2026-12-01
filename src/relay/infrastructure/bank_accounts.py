"""Bank accounts and their branches.

A receipt is checked against the bank SMS of the accounts that serve its
phone's branch: accounts for all branches, and accounts listed for that
branch. Each bank SMS belongs to a branch too (the dashboard and Bank SMS
page show a branch's own): an SMS that confirmed a receipt belongs to that
receipt's branch; any other SMS belongs to its account's branch when the
account serves only one, otherwise to the company's main branch.
"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from relay.infrastructure.models import BankAccountBranchRow, BankAccountRow, DeviceRow
from relay.infrastructure.processing_models import ReceiptCandidateRow
from relay.infrastructure.sms_verification_models import SmsVerificationRow
from relay.infrastructure.tenancy import BranchRow, all_branches


async def sms_phones_for(session: AsyncSession, device_id: UUID) -> list[UUID]:
    """The bank SMS phones whose messages may confirm this phone's receipts."""
    branch = await session.scalar(
        select(DeviceRow.branch_id).where(DeviceRow.id == device_id)
    )
    if branch is None:
        return []
    serves = or_(
        BankAccountRow.all_branches.is_(True),
        select(BankAccountBranchRow.branch_id)
        .where(
            BankAccountBranchRow.account_id == BankAccountRow.id,
            BankAccountBranchRow.branch_id == branch,
        )
        .exists(),
    )
    rows = await session.scalars(
        select(DeviceRow.id)
        .join(BankAccountRow, BankAccountRow.id == DeviceRow.bank_account_id)
        .where(
            BankAccountRow.active.is_(True),
            serves,
            DeviceRow.id != device_id,
            DeviceRow.deleted_at.is_(None),
        )
        .order_by(DeviceRow.created_at, DeviceRow.id)
    )
    return list(rows)


async def sms_phones_by_device(session: AsyncSession) -> dict[UUID, set[UUID]]:
    """Every phone with bank SMS phones to check its receipts against."""
    accounts = list(
        await session.execute(
            select(BankAccountRow.id, BankAccountRow.all_branches).where(
                BankAccountRow.active.is_(True)
            )
        )
    )
    if not accounts:
        return {}
    phones_of: dict[UUID, set[UUID]] = {}
    for phone, account in await session.execute(
        select(DeviceRow.id, DeviceRow.bank_account_id).where(
            DeviceRow.bank_account_id.in_([account for account, _ in accounts]),
            DeviceRow.deleted_at.is_(None),
        )
    ):
        phones_of.setdefault(account, set()).add(phone)
    everywhere: set[UUID] = set()
    for account, for_all in accounts:
        if for_all:
            everywhere |= phones_of.get(account, set())
    by_branch: dict[UUID, set[UUID]] = {}
    for account, branch in await session.execute(
        select(BankAccountBranchRow.account_id, BankAccountBranchRow.branch_id)
    ):
        by_branch.setdefault(branch, set()).update(phones_of.get(account, set()))
    result: dict[UUID, set[UUID]] = {}
    for device, branch in await session.execute(
        select(DeviceRow.id, DeviceRow.branch_id).where(DeviceRow.deleted_at.is_(None))
    ):
        phones = (everywhere | by_branch.get(branch, set())) - {device}
        if phones:
            result[device] = phones
    return result


async def give_account(session: AsyncSession, sms_device_id: UUID) -> None:
    """A phone named as a bank SMS phone without an account gets one for all
    branches, named after it (what linking it to a receipts phone meant)."""
    device = await session.get(DeviceRow, sms_device_id)
    if device is None or device.bank_account_id is not None:
        return
    session.add(
        BankAccountRow(
            id=device.id,
            name=device.name,
            all_branches=True,
            active=True,
            created_at=datetime.now(UTC),
        )
    )
    await session.flush()
    device.bank_account_id = device.id


async def main_branch(session: AsyncSession) -> UUID | None:
    """The company's first active branch: where unclaimed bank SMS go."""
    found: UUID | None = await session.scalar(
        select(BranchRow.id)
        .order_by(BranchRow.active.desc(), BranchRow.created_at, BranchRow.id)
        .limit(1)
    )
    return found


async def sms_branches(
    session: AsyncSession, events: list[tuple[UUID, UUID]]
) -> dict[UUID, UUID | None]:
    """The branch each bank SMS (event id, phone id) belongs to."""
    if not events:
        return {}
    ids = [event for event, _ in events]
    claimed: dict[UUID, UUID] = {}
    found = await session.execute(
        select(SmsVerificationRow.sms_event_id, ReceiptCandidateRow.branch_id)
        .join(
            ReceiptCandidateRow,
            ReceiptCandidateRow.id == SmsVerificationRow.candidate_id,
        )
        .where(SmsVerificationRow.sms_event_id.in_(ids)),
        execution_options=all_branches(),
    )
    for event_id, owner in found.all():
        if event_id is not None:
            claimed[event_id] = owner
    phones = {device for _, device in events}
    account_of: dict[UUID, UUID | None] = {}
    listed_phones = await session.execute(
        select(DeviceRow.id, DeviceRow.bank_account_id).where(DeviceRow.id.in_(phones))
    )
    for phone, account in listed_phones.all():
        account_of[phone] = account
    accounts = {account for account in account_of.values() if account is not None}
    only: dict[UUID, UUID] = {}
    if accounts:
        scoped = await session.execute(
            select(BankAccountRow.id, BankAccountBranchRow.branch_id)
            .join(
                BankAccountBranchRow,
                BankAccountBranchRow.account_id == BankAccountRow.id,
            )
            .where(
                BankAccountRow.id.in_(accounts),
                BankAccountRow.all_branches.is_(False),
            )
        )
        listed: dict[UUID, list[UUID]] = {}
        for account, branch in scoped.all():
            listed.setdefault(account, []).append(branch)
        only = {
            account: found[0] for account, found in listed.items() if len(found) == 1
        }
    main = await main_branch(session)
    result: dict[UUID, UUID | None] = {}
    for event, device in events:
        if event in claimed:
            result[event] = claimed[event]
            continue
        account = account_of.get(device)
        result[event] = only.get(account, main) if account is not None else main
    return result
