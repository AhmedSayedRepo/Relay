from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from relay.application.sms_verification import SmsVerificationService
from relay.application.sms_verification_ports import (
    BankSms,
    DayReceipt,
    SmsEvent,
    SmsVerificationUnitOfWork,
    StoredVerification,
)
from relay.domain.review_trust import reviewed_value
from relay.domain.sms_verification import (
    Decision,
    MatchMethod,
    MatchWindow,
    ReceiptFacts,
    SmsDirection,
    SmsFacts,
    VerificationStatus,
)
from relay.infrastructure.bank_accounts import (
    give_account,
    sms_branches,
    sms_phones_by_device,
    sms_phones_for,
)
from relay.infrastructure.config import Settings
from relay.infrastructure.datetime_utils import aware
from relay.infrastructure.event_models import RawEventRow
from relay.infrastructure.models import DeviceRow
from relay.infrastructure.processing_models import ReceiptCandidateRow
from relay.infrastructure.sms_verification_models import (
    SmsSourceLinkRow,
    SmsVerificationRow,
)
from relay.infrastructure.tenancy import current_branch


def _sender(payload: object) -> str | None:
    sender = payload.get("sender") if isinstance(payload, dict) else None
    return sender if isinstance(sender, str) else None


def _amounts(resolution: object) -> frozenset[Decimal]:
    """Every amount the receipt shows: confirmed, or suggested by a reader."""
    fields = resolution.get("fields") if isinstance(resolution, dict) else None
    field = fields.get("amount") if isinstance(fields, dict) else None
    if not isinstance(field, dict):
        return frozenset()
    listed = field.get("candidates")
    values = [field.get("value")] + [
        item.get("normalized_value") or item.get("value")
        for item in (listed if isinstance(listed, list) else [])
        if isinstance(item, dict)
    ]
    found: set[Decimal] = set()
    for value in values:
        try:
            found.add(Decimal(str(value).replace(",", "")))
        except (InvalidOperation, ValueError):
            continue
    return frozenset(found)


def build_sms_verification_service(
    uow: SmsVerificationUnitOfWork, settings: Settings
) -> SmsVerificationService:
    return SmsVerificationService(
        uow,
        zone=ZoneInfo(settings.receipt_timezone),
        window=MatchWindow(
            before=timedelta(minutes=settings.sms_match_before_minutes),
            after=timedelta(minutes=settings.sms_match_after_minutes),
        ),
        lookback_days=settings.raw_event_retention_days,
    )


def _receipt(
    row: ReceiptCandidateRow, sources: frozenset[UUID], direction: SmsDirection
) -> ReceiptFacts | None:
    values = {
        name: reviewed_value(row.resolution_result, name)
        for name in ("amount", "currency", "date", "time")
    }
    if any(value is None for value in values.values()):
        return None
    try:
        amount = Decimal(str(values["amount"])).quantize(Decimal("0.01"))
        local = datetime.fromisoformat(f"{values['date']}T{values['time']}")
    except (InvalidOperation, ValueError):
        return None
    if local.tzinfo is not None or amount <= 0:
        return None
    return ReceiptFacts(
        row.id,
        amount,
        str(values["currency"]).upper(),
        local,
        aware(row.created_at),
        sources,
        direction,
    )


def _stored(row: SmsVerificationRow) -> StoredVerification:
    sms = None
    if (
        row.sms_event_id is not None
        and row.sms_device_id is not None
        and row.sms_occurred_at is not None
        and row.sms_amount is not None
        and row.sms_currency is not None
    ):
        sms = SmsFacts(
            row.sms_event_id,
            row.sms_device_id,
            row.sms_amount,
            row.sms_currency,
            aware(row.sms_occurred_at),
            SmsDirection(row.sms_direction or SmsDirection.IN.value),
            row.sms_stated_at,
        )
    return StoredVerification(
        row.candidate_id,
        VerificationStatus(row.status),
        MatchMethod(row.method),
        sms,
        row.option_count,
        row.decided_by,
        aware(row.updated_at),
    )


class SqlSmsVerificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def existing_devices(self, device_ids: set[UUID]) -> set[UUID]:
        if not device_ids:
            return set()
        rows = await self.session.scalars(
            select(DeviceRow.id).where(DeviceRow.id.in_(device_ids))
        )
        return set(rows)

    async def sms_sources(self, device_id: UUID) -> list[UUID]:
        """Bank SMS phones of the accounts serving this phone's branch."""
        return await sms_phones_for(self.session, device_id)

    async def sms_devices(self) -> list[UUID]:
        """Phones that have sent bank SMS, for receipt phones not linked to one."""
        rows = await self.session.scalars(
            select(RawEventRow.device_id)
            .where(RawEventRow.collector == "sms")
            .distinct()
        )
        return list(rows)

    async def day_matched(self) -> set[UUID]:
        rows = await self.session.scalars(
            select(SmsVerificationRow.candidate_id).where(
                SmsVerificationRow.method == MatchMethod.DAY.value
            )
        )
        return set(rows)

    async def sms_direction(self, device_id: UUID) -> SmsDirection:
        value = await self.session.scalar(
            select(DeviceRow.sms_direction).where(DeviceRow.id == device_id)
        )
        return SmsDirection(value) if value in ("IN", "OUT") else SmsDirection.IN

    async def set_sms_sources(
        self,
        device_id: UUID,
        sources: list[UUID],
        direction: SmsDirection,
        actor_id: UUID,
        now: datetime,
    ) -> None:
        await self.session.execute(
            delete(SmsSourceLinkRow).where(
                SmsSourceLinkRow.receipt_device_id == device_id
            )
        )
        device = await self.session.get(DeviceRow, device_id)
        if device is not None:
            device.sms_direction = direction.value
        for source in sources:
            # Naming a bank SMS phone gives it an account for all branches.
            await give_account(self.session, source)
            self.session.add(
                SmsSourceLinkRow(
                    receipt_device_id=device_id,
                    sms_device_id=source,
                    direction=direction.value,
                    created_by=actor_id,
                    created_at=now,
                )
            )
        await self.session.flush()

    async def candidate_device(self, candidate_id: UUID) -> UUID | None:
        device_id: UUID | None = await self.session.scalar(
            select(ReceiptCandidateRow.device_id).where(
                ReceiptCandidateRow.id == candidate_id
            )
        )
        return device_id

    async def eligible_receipts(
        self, *, since: datetime | None = None, candidate_id: UUID | None = None
    ) -> list[ReceiptFacts]:
        # Each phone's receipts against its branch's bank accounts.
        links = await sms_phones_by_device(self.session)
        directions = {
            device: SmsDirection(value) if value in ("IN", "OUT") else SmsDirection.IN
            for device, value in (
                await self.session.execute(
                    select(DeviceRow.id, DeviceRow.sms_direction).where(
                        DeviceRow.id.in_(links)
                    )
                )
            ).tuples()
        }
        if not links:
            return []
        statement = select(ReceiptCandidateRow).where(
            ReceiptCandidateRow.device_id.in_(links),
            ReceiptCandidateRow.duplicate_of_candidate_id.is_(None),
            ReceiptCandidateRow.review_status != "REJECTED",
            ReceiptCandidateRow.resolution_result.is_not(None),
        )
        if since is not None:
            statement = statement.where(ReceiptCandidateRow.created_at >= since)
        if candidate_id is not None:
            statement = statement.where(ReceiptCandidateRow.id == candidate_id)
        rows = await self.session.scalars(
            statement.order_by(ReceiptCandidateRow.created_at, ReceiptCandidateRow.id)
        )
        facts = []
        for row in rows:
            receipt = _receipt(
                row, frozenset(links[row.device_id]), directions[row.device_id]
            )
            if receipt is not None:
                facts.append(receipt)
        return facts

    async def sms_events(
        self, device_ids: set[UUID], since: datetime, until: datetime
    ) -> list[SmsEvent]:
        if not device_ids:
            return []
        rows = await self.session.scalars(
            select(RawEventRow)
            .where(
                RawEventRow.device_id.in_(device_ids),
                RawEventRow.collector == "sms",
                RawEventRow.occurred_at >= since,
                RawEventRow.occurred_at <= until,
            )
            .order_by(RawEventRow.occurred_at, RawEventRow.id)
            .limit(5000)
        )
        events = []
        for row in rows:
            body = row.payload.get("body") if isinstance(row.payload, dict) else None
            if isinstance(body, str):
                events.append(
                    SmsEvent(
                        row.id,
                        row.device_id,
                        aware(row.occurred_at),
                        body,
                        _sender(row.payload),
                    )
                )
        return events

    async def bank_sms(
        self, since: datetime, until: datetime, device_id: UUID | None
    ) -> list[BankSms]:
        statement = (
            select(RawEventRow, DeviceRow.name, SmsVerificationRow.candidate_id)
            .join(DeviceRow, DeviceRow.id == RawEventRow.device_id)
            .outerjoin(
                SmsVerificationRow,
                (SmsVerificationRow.sms_event_id == RawEventRow.id)
                & (SmsVerificationRow.status == VerificationStatus.VERIFIED.value),
            )
            .where(
                RawEventRow.collector == "sms",
                RawEventRow.occurred_at >= since,
                RawEventRow.occurred_at < until,
            )
            .order_by(RawEventRow.occurred_at.desc(), RawEventRow.id)
            .limit(5000)
        )
        if device_id is not None:
            statement = statement.where(RawEventRow.device_id == device_id)
        found = []
        for row, name, candidate_id in await self.session.execute(statement):
            payload = row.payload if isinstance(row.payload, dict) else {}
            body, sender = payload.get("body"), payload.get("sender")
            found.append(
                BankSms(
                    row.id,
                    row.device_id,
                    name,
                    sender if isinstance(sender, str) else None,
                    body if isinstance(body, str) else "",
                    aware(row.occurred_at),
                    candidate_id,
                    bool((row.metadata_json or {}).get("instapay_seen")),
                    aware(row.captured_at),
                    aware(row.received_at),
                    (row.metadata_json or {}).get("delivery"),
                )
            )
        if current_branch(self.session) is not None:
            # One branch shown: its own bank SMS only (see bank_accounts).
            owner = await sms_branches(
                self.session, [(sms.event_id, sms.device_id) for sms in found]
            )
            branch = current_branch(self.session)
            found = [sms for sms in found if owner.get(sms.event_id) == branch]
        return found

    async def sms_origin(self, event_id: UUID) -> tuple[str | None, bool] | None:
        row = await self.session.get(RawEventRow, event_id)
        if row is None:
            return None
        payload = row.payload if isinstance(row.payload, dict) else {}
        sender = payload.get("sender")
        return (
            sender if isinstance(sender, str) else None,
            bool((row.metadata_json or {}).get("instapay_seen")),
        )

    async def day_receipts(self, since: datetime, until: datetime) -> list[DayReceipt]:
        rows = await self.session.execute(
            select(
                ReceiptCandidateRow.id,
                RawEventRow.occurred_at,
                ReceiptCandidateRow.review_status,
                ReceiptCandidateRow.hidden_reason,
                ReceiptCandidateRow.resolution_result,
            )
            .join(RawEventRow, RawEventRow.id == ReceiptCandidateRow.raw_event_id)
            .where(
                RawEventRow.occurred_at >= since,
                RawEventRow.occurred_at < until,
            )
            .limit(5000)
        )
        return [
            DayReceipt(
                candidate_id,
                aware(occurred),
                "HIDDEN" if hidden else str(status),
                _amounts(resolution),
            )
            for candidate_id, occurred, status, hidden, resolution in rows
        ]

    async def get(self, candidate_id: UUID) -> StoredVerification | None:
        row = await self.session.get(SmsVerificationRow, candidate_id)
        return _stored(row) if row else None

    async def manual_rows(self) -> dict[UUID, StoredVerification]:
        rows = await self.session.scalars(
            select(SmsVerificationRow).where(
                SmsVerificationRow.method == MatchMethod.MANUAL.value
            )
        )
        return {row.candidate_id: _stored(row) for row in rows}

    async def delete_auto_since(self, since: datetime) -> None:
        recent = select(ReceiptCandidateRow.id).where(
            ReceiptCandidateRow.created_at >= since
        )
        await self.session.execute(
            delete(SmsVerificationRow).where(
                SmsVerificationRow.method == MatchMethod.AUTO.value,
                SmsVerificationRow.candidate_id.in_(recent),
            )
        )
        await self.session.flush()

    async def held_events(self, *, except_candidate: UUID | None = None) -> set[UUID]:
        statement = select(SmsVerificationRow.sms_event_id).where(
            SmsVerificationRow.sms_event_id.is_not(None)
        )
        if except_candidate is not None:
            statement = statement.where(
                SmsVerificationRow.candidate_id != except_candidate
            )
        return {value for value in await self.session.scalars(statement) if value}

    def _row(
        self,
        candidate_id: UUID,
        status: VerificationStatus,
        method: MatchMethod,
        sms: SmsFacts | None,
        option_count: int,
        decided_by: UUID | None,
        now: datetime,
    ) -> SmsVerificationRow:
        return SmsVerificationRow(
            candidate_id=candidate_id,
            status=status.value,
            method=method.value,
            sms_event_id=sms.event_id if sms else None,
            sms_device_id=sms.device_id if sms else None,
            sms_occurred_at=sms.occurred_at if sms else None,
            sms_amount=sms.amount if sms else None,
            sms_currency=sms.currency if sms else None,
            sms_direction=sms.direction.value if sms else None,
            sms_stated_at=sms.stated_local if sms else None,
            option_count=option_count,
            decided_by=decided_by,
            updated_at=now,
        )

    async def add_decisions(self, decisions: list[Decision], now: datetime) -> None:
        for decision in decisions:
            self.session.add(
                self._row(
                    decision.candidate_id,
                    decision.status,
                    MatchMethod.AUTO,
                    decision.sms,
                    decision.option_count,
                    None,
                    now,
                )
            )
        await self.session.flush()

    async def save(self, verification: StoredVerification) -> None:
        await self.delete(verification.candidate_id)
        self.session.add(
            self._row(
                verification.candidate_id,
                verification.status,
                verification.method,
                verification.sms,
                verification.option_count,
                verification.decided_by,
                verification.updated_at,
            )
        )
        await self.session.flush()

    async def delete(self, candidate_id: UUID) -> None:
        await self.session.execute(
            delete(SmsVerificationRow).where(
                SmsVerificationRow.candidate_id == candidate_id
            )
        )
        await self.session.flush()
