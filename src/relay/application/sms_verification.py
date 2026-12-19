"""Verify receipts from one phone against bank SMS collected on another."""

import logging
from collections import Counter
from datetime import UTC, datetime, timedelta, tzinfo
from decimal import Decimal, InvalidOperation
from uuid import UUID

from relay.application.errors import Conflict, NotFound
from relay.application.sms_verification_ports import (
    DayReceipt,
    SmsEvent,
    SmsVerificationUnitOfWork,
    StoredVerification,
)
from relay.domain.agent import JsonValue
from relay.domain.delivery import explain
from relay.domain.events import INSTAPAY_SENDER
from relay.domain.search import has_amount, has_text
from relay.domain.sms_verification import (
    MAX_SMS_SOURCES,
    WAITING_HOURS,
    MatchMethod,
    MatchWindow,
    ReceiptFacts,
    SmsDirection,
    SmsFacts,
    VerificationStatus,
    compatible,
    decide,
    parse_bank_sms,
)

logger = logging.getLogger(__name__)
SEARCH_HOURS = WAITING_HOURS
# A receipt screenshot usually lands in the folder shortly after the transfer.
# Within FOLDER_NEAR the SMS time is trusted as the receipt time; up to
# FOLDER_BEFORE the SMS still identifies the payment, but the operator must
# enter the receipt's date and time and they must agree with the SMS.
FOLDER_NEAR = timedelta(hours=2)
FOLDER_BEFORE = timedelta(hours=12)
FOLDER_AFTER = timedelta(minutes=10)


def _facts(events: list[SmsEvent]) -> list[SmsFacts]:
    facts = []
    for event in events:
        parsed = parse_bank_sms(event.body, event.sender)
        if parsed is not None:
            facts.append(
                SmsFacts(
                    event.event_id,
                    event.device_id,
                    parsed.amount,
                    parsed.currency,
                    event.occurred_at,
                    parsed.direction,
                    parsed.stated_local,
                )
            )
    return facts


def sms_source(sender: str | None, instapay_seen: bool) -> str:
    """Who showed the transfer: "bank" (bank SMS), "instapay" (only the
    InstaPay notification) or "both"."""
    if sender == INSTAPAY_SENDER:
        return "instapay"
    return "both" if instapay_seen else "bank"


def _sms_json(sms: SmsFacts, *, in_window: bool | None = None) -> dict[str, JsonValue]:
    value: dict[str, JsonValue] = {
        "event_id": str(sms.event_id),
        "device_id": str(sms.device_id),
        "amount": f"{sms.amount:.2f}",
        "currency": sms.currency,
        "occurred_at": sms.occurred_at.astimezone(UTC).isoformat(),
        "direction": str(sms.direction),
        "stated_time": sms.stated_local.isoformat() if sms.stated_local else None,
    }
    if in_window is not None:
        value["in_window"] = in_window
    return value


# Why an incoming SMS confirmed nothing, most useful first.
UNUSED_REASONS = ("waiting", "rejected", "hidden", "receipt_used")
# A receipt this close to an SMS with no receipt of its amount is a lead.
NEARBY = timedelta(minutes=30)
NEARBY_KINDS = {"NEEDS_REVIEW": "waiting", "REJECTED": "rejected", "HIDDEN": "rejected"}


def unused_reason(
    at: datetime, amount: Decimal, receipts: list[DayReceipt], zone: tzinfo
) -> tuple[str, UUID | None]:
    """Why an SMS was not used, from receipts that reached a phone the same
    day showing its amount: one waits in Review, was rejected, was hidden
    (not a receipt, or a copy), or was already confirmed by another SMS.
    "nearby_waiting" / "nearby_rejected" when none shows it but one that
    waits or was rejected reached the phone within NEARBY of the SMS;
    "no_receipt" when neither (never sent, or its amount was misread)."""
    day = at.astimezone(zone).date()
    found: dict[str, UUID] = {}
    for receipt in receipts:
        if receipt.folder_at.astimezone(zone).date() != day:
            continue
        if amount not in receipt.amounts:
            continue
        kind = {
            "NEEDS_REVIEW": "waiting",
            "REJECTED": "rejected",
            "HIDDEN": "hidden",
            "AUTO_ACCEPTED": "receipt_used",
        }.get(receipt.status)
        if kind is not None:
            found.setdefault(kind, receipt.candidate_id)
    for kind in UNUSED_REASONS:
        if kind in found:
            return kind, found[kind]
    # No receipt shows this amount, but one that reached the phone at about
    # the same time waits or was rejected: likely this transfer, misread.
    near = [
        receipt
        for receipt in receipts
        if receipt.status in NEARBY_KINDS and abs(receipt.folder_at - at) <= NEARBY
    ]
    if near:
        closest = min(near, key=lambda receipt: abs(receipt.folder_at - at))
        return "nearby_" + NEARBY_KINDS[closest.status], closest.candidate_id
    return "no_receipt", None


class SmsVerificationService:
    def __init__(
        self,
        uow: SmsVerificationUnitOfWork,
        *,
        zone: tzinfo,
        window: MatchWindow,
        lookback_days: int,
    ) -> None:
        self.uow = uow
        self.repo = uow.sms_verification
        self.zone = zone
        self.window = window
        self.lookback = timedelta(days=lookback_days)

    async def bank_sms(
        self,
        since: datetime,
        until: datetime,
        *,
        device_id: UUID | None = None,
        status: str | None = None,
        search: str | None = None,
        search_field: str = "all",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, JsonValue]:
        """Every bank SMS in the window: matched to a receipt, unused, or
        without a readable amount. Bodies stay out (admin-only data)."""
        rows: list[JsonValue] = []
        counts = {"MATCHED": 0, "UNUSED": 0, "NO_AMOUNT": 0}
        unused: dict[str, Decimal] = {}
        # Receipts from the same days, to say why an SMS was not used.
        receipts = await self.repo.day_receipts(
            since - timedelta(days=1), until + timedelta(days=1)
        )
        for sms in await self.repo.bank_sms(since, until, device_id):
            parsed = parse_bank_sms(sms.body, sms.sender)
            state = "UNUSED"
            if parsed is None:
                state = "NO_AMOUNT"
            elif sms.candidate_id is not None:
                state = "MATCHED"
            counts[state] += 1
            if parsed is not None and state == "UNUSED":
                unused[parsed.currency] = (
                    unused.get(parsed.currency, Decimal(0)) + parsed.amount
                )
            if status and state != status:
                continue
            if search and not _sms_matches(
                search,
                search_field,
                f"{parsed.amount:.2f}" if parsed else None,
                sms.sender,
                sms.device_name,
            ):
                continue
            why: tuple[str | None, UUID | None] = (None, None)
            if parsed is not None and state == "UNUSED":
                why = unused_reason(sms.occurred_at, parsed.amount, receipts, self.zone)
            rows.append(
                {
                    "event_id": str(sms.event_id),
                    "device_id": str(sms.device_id),
                    "device_name": sms.device_name,
                    "sender": sms.sender,
                    "source": sms_source(sms.sender, sms.instapay_seen),
                    "occurred_at": sms.occurred_at.astimezone(UTC).isoformat(),
                    "amount": f"{parsed.amount:.2f}" if parsed else None,
                    "currency": parsed.currency if parsed else None,
                    "direction": str(parsed.direction) if parsed else None,
                    "status": state,
                    "candidate_id": (
                        str(sms.candidate_id) if sms.candidate_id else None
                    ),
                    "reason": why[0],
                    "reason_candidate_id": str(why[1]) if why[1] else None,
                    "delay": (
                        explain(
                            sms.occurred_at,
                            sms.captured_at,
                            sms.received_at,
                            sms.delivery,
                        )
                        if sms.captured_at and sms.received_at
                        else None
                    ),
                }
            )
        return {
            "items": rows[offset : offset + limit],
            "total": len(rows),
            "limit": limit,
            "offset": offset,
            "counts": {key: value for key, value in counts.items()},
            "unused_totals": [
                {"currency": currency, "amount": f"{amount:.2f}"}
                for currency, amount in sorted(unused.items())
            ],
        }

    async def sources(self, device_id: UUID) -> tuple[list[UUID], SmsDirection]:
        if not await self.repo.existing_devices({device_id}):
            raise NotFound("Device not found.")
        return (
            await self.repo.sms_sources(device_id),
            await self.repo.sms_direction(device_id),
        )

    async def set_sources(
        self,
        device_id: UUID,
        sources: list[UUID],
        actor_id: UUID,
        direction: SmsDirection = SmsDirection.IN,
    ) -> tuple[list[UUID], SmsDirection]:
        unique = list(dict.fromkeys(sources))
        if not await self.repo.existing_devices({device_id}):
            raise NotFound("Device not found.")
        if device_id in unique:
            raise Conflict("A device cannot verify its own receipts.")
        if len(unique) > MAX_SMS_SOURCES:
            raise Conflict("Too many SMS phones for one device.")
        if await self.repo.existing_devices(set(unique)) != set(unique):
            raise NotFound("SMS device not found.")
        await self.repo.set_sms_sources(
            device_id, unique, direction, actor_id, datetime.now(UTC)
        )
        await self.uow.commit()
        return unique, direction

    async def run(self, now: datetime | None = None) -> dict[str, int]:
        now = now or datetime.now(UTC)
        since = now - self.lookback
        manual = set()
        for candidate_id, row in (await self.repo.manual_rows()).items():
            receipt = await self._receipt(candidate_id)
            if (
                receipt is None
                or row.sms is None
                or row.sms.amount != receipt.amount
                or row.sms.currency != receipt.currency
                or row.sms.device_id not in receipt.sms_devices
                or row.sms.direction != receipt.direction
            ):
                # The receipt was corrected or unlinked after the operator's pick.
                await self.repo.delete(candidate_id)
            else:
                manual.add(candidate_id)
        # Same-day matches made by the auto-confirm check are kept as they are.
        fixed = manual | await self.repo.day_matched()
        receipts = [
            receipt
            for receipt in await self.repo.eligible_receipts(since=since)
            if receipt.candidate_id not in fixed
        ]
        await self.repo.delete_auto_since(since)
        taken = frozenset(await self.repo.held_events())
        devices = {device for receipt in receipts for device in receipt.sms_devices}
        events = (
            await self.repo.sms_events(devices, since - timedelta(days=1), now)
            if devices
            else []
        )
        decisions = decide(
            receipts,
            _facts(events),
            zone=self.zone,
            window=self.window,
            now=now,
            taken=taken,
        )
        await self.repo.add_decisions(decisions, now)
        await self.uow.commit()
        counts = Counter(str(decision.status) for decision in decisions)
        summary = {
            status.value.lower(): counts.get(status.value, 0)
            for status in VerificationStatus
        }
        logger.info("sms_verification.run", extra=summary)
        return summary

    async def matches_reading(
        self,
        device_id: UUID,
        candidate_id: UUID,
        values: dict[str, str],
        exclude: frozenset[UUID] = frozenset(),
    ) -> UUID | None:
        """The one free bank SMS that fits an unreviewed reading's amount,
        currency, date and time, or None when there is none or several."""
        sources = frozenset(await self.repo.sms_sources(device_id))
        if not sources:
            return None
        try:
            amount = Decimal(values["amount"]).quantize(Decimal("0.01"))
            local = datetime.fromisoformat(f"{values['date']}T{values['time']}")
        except (KeyError, InvalidOperation, ValueError):
            return None
        if local.tzinfo is not None or amount <= 0:
            return None
        receipt = ReceiptFacts(
            candidate_id,
            amount,
            values.get("currency", "").upper(),
            local,
            datetime.now(UTC),
            sources,
            await self.repo.sms_direction(device_id),
        )
        held = await self.repo.held_events(except_candidate=candidate_id)
        centre = local.replace(tzinfo=self.zone).astimezone(UTC)
        span = timedelta(hours=SEARCH_HOURS)
        events = await self.repo.sms_events(set(sources), centre - span, centre + span)
        found = [
            sms
            for sms in _facts(events)
            if sms.event_id not in held
            and sms.event_id not in exclude
            and compatible(receipt, sms, self.zone, self.window)
        ]
        return found[0].event_id if len(found) == 1 else None

    async def match_by_folder_time(
        self,
        device_id: UUID,
        candidate_id: UUID,
        amount: str,
        currency: str,
        folder_at: datetime,
        exclude: frozenset[UUID] = frozenset(),
    ) -> tuple[UUID, datetime, bool] | None:
        """For a receipt whose own date and time cannot be read: the one free
        bank SMS with this amount from up to 12 hours before the image reached
        the folder, its local transfer time, and whether it is within 2 hours
        (near). None when there is none or several."""
        sources = frozenset(await self.repo.sms_sources(device_id))
        try:
            value = Decimal(amount).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None
        if not sources or value <= 0 or folder_at.tzinfo is None:
            return None
        direction = await self.repo.sms_direction(device_id)
        held = await self.repo.held_events(except_candidate=candidate_id)
        start, end = folder_at - FOLDER_BEFORE, folder_at + FOLDER_AFTER
        events = await self.repo.sms_events(
            set(sources), start - timedelta(days=1), end + timedelta(days=1)
        )
        found = []
        for sms in _facts(events):
            moment = (
                sms.stated_local.replace(tzinfo=self.zone)
                if sms.stated_local is not None
                else sms.occurred_at
            )
            if (
                sms.event_id not in held
                and sms.event_id not in exclude
                and sms.device_id in sources
                and sms.direction == direction
                and sms.amount == value
                and sms.currency == currency.upper()
                and start <= moment <= end
            ):
                found.append((sms.event_id, moment.astimezone(self.zone)))
        if len(found) != 1:
            return None
        event_id, moment = found[0]
        near = moment >= folder_at - FOLDER_NEAR
        return event_id, moment.replace(tzinfo=None, second=0, microsecond=0), near

    async def free_amounts(
        self,
        device_id: UUID,
        candidate_id: UUID,
        folder_at: datetime,
        since: datetime | None = None,
    ) -> list[Decimal]:
        """Amounts of incoming bank SMS no receipt has claimed, of the photo's
        local day (or from ``since``, the evening before): what a photo the
        readers could not read may still prove."""
        if folder_at.tzinfo is None:
            return []
        sources = set(await self.repo.sms_sources(device_id))
        if not sources:
            # Never the receipt's own phone: it cannot vouch for itself.
            sources = set(await self.repo.sms_devices()) - {device_id}
        if not sources:
            return []
        day = folder_at.astimezone(self.zone).date()
        start = datetime(day.year, day.month, day.day, tzinfo=self.zone)
        earliest = min(start, since) if since is not None else start
        held = await self.repo.held_events(except_candidate=candidate_id)
        events = await self.repo.sms_events(
            sources, earliest, start + timedelta(hours=24)
        )
        return sorted(
            {
                sms.amount
                for sms in _facts(events)
                if sms.event_id not in held
                and sms.device_id in sources
                and sms.direction == SmsDirection.IN
                and earliest <= sms.occurred_at < start + timedelta(hours=24)
            }
        )

    async def match_by_day(
        self,
        device_id: UUID,
        candidate_id: UUID,
        amount: str,
        currency: str,
        folder_at: datetime,
        exclude: frozenset[UUID] = frozenset(),
        since: datetime | None = None,
        near: tuple[datetime, datetime] | None = None,
    ) -> SmsFacts | None:
        """The earliest free incoming bank SMS with this amount that arrived
        on the same local day as the receipt image. Time of day does not
        matter. An earlier day matches only from ``since`` (paid late in the
        evening, photo after midnight), and only when that day has none. With
        ``near``, only an SMS inside that time span counts, whatever the day."""
        try:
            value = Decimal(amount).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None
        if value <= 0 or folder_at.tzinfo is None:
            return None
        sources = set(await self.repo.sms_sources(device_id))
        if not sources:
            # Never the receipt's own phone: it cannot vouch for itself.
            sources = set(await self.repo.sms_devices()) - {device_id}
        if not sources:
            return None
        day = folder_at.astimezone(self.zone).date()
        start = datetime(day.year, day.month, day.day, tzinfo=self.zone)
        earliest = min(start, since) if since is not None else start
        if near is not None:
            earliest = min(earliest, near[0])
        held = await self.repo.held_events(except_candidate=candidate_id)
        latest = start + timedelta(hours=25)
        if near is not None:
            latest = max(latest, near[1])
        events = await self.repo.sms_events(
            sources, earliest - timedelta(hours=1), latest
        )
        free = [
            sms
            for sms in sorted(_facts(events), key=lambda item: item.occurred_at)
            if sms.event_id not in held
            and sms.event_id not in exclude
            and sms.device_id in sources
            and sms.direction == SmsDirection.IN
            and sms.amount == value
            and sms.currency == currency.upper()
        ]
        if near is not None:
            return next(
                (sms for sms in free if near[0] <= sms.occurred_at <= near[1]), None
            )
        for sms in free:
            if sms.occurred_at.astimezone(self.zone).date() == day:
                return sms
        for sms in reversed(free):
            if since is not None and since <= sms.occurred_at < start:
                return sms  # the latest one before midnight
        return None

    async def record_day_match(
        self, candidate_id: UUID, sms: SmsFacts, actor_id: UUID
    ) -> None:
        await self.repo.save(
            StoredVerification(
                candidate_id,
                VerificationStatus.VERIFIED,
                MatchMethod.DAY,
                sms,
                1,
                actor_id,
                datetime.now(UTC),
            )
        )
        await self.uow.commit()

    async def _receipt(self, candidate_id: UUID) -> ReceiptFacts | None:
        found = await self.repo.eligible_receipts(candidate_id=candidate_id)
        return found[0] if found else None

    async def _options(self, receipt: ReceiptFacts) -> list[tuple[SmsFacts, bool]]:
        held = await self.repo.held_events(except_candidate=receipt.candidate_id)
        centre = receipt.local_time.replace(tzinfo=self.zone).astimezone(UTC)
        span = timedelta(hours=SEARCH_HOURS)
        events = await self.repo.sms_events(
            set(receipt.sms_devices), centre - span, centre + span
        )
        options = []
        for sms in _facts(events):
            if sms.event_id in held:
                continue
            if (
                sms.amount != receipt.amount
                or sms.currency != receipt.currency
                or sms.direction != receipt.direction
            ):
                continue
            options.append((sms, compatible(receipt, sms, self.zone, self.window)))
        options.sort(key=lambda item: (not item[1], item[0].occurred_at))
        return options

    async def detail(self, candidate_id: UUID) -> dict[str, JsonValue]:
        device_id = await self.repo.candidate_device(candidate_id)
        if device_id is None:
            raise NotFound("Receipt not found.")
        stored = await self.repo.get(candidate_id)
        receipt = await self._receipt(candidate_id)
        if stored is not None:
            state = str(stored.status)
        elif not await self.repo.sms_sources(device_id):
            state = "NOT_SET_UP"
        elif receipt is None:
            state = "NOT_READY"
        else:
            state = "NOT_CHECKED"
        options: list[JsonValue] = []
        if receipt is not None and state != VerificationStatus.VERIFIED:
            options = [
                _sms_json(sms, in_window=in_window)
                for sms, in_window in await self._options(receipt)
            ]
        origin = (
            await self.repo.sms_origin(stored.sms.event_id)
            if stored and stored.sms
            else None
        )
        return {
            "candidate_id": str(candidate_id),
            "status": state,
            "method": str(stored.method) if stored else None,
            "sms": _sms_json(stored.sms) if stored and stored.sms else None,
            # Who showed the transfer: bank SMS, InstaPay notification, or both.
            "source": sms_source(*origin) if origin else None,
            "option_count": stored.option_count if stored else 0,
            "options": options,
        }

    async def confirm(
        self, candidate_id: UUID, event_id: UUID, actor_id: UUID
    ) -> dict[str, JsonValue]:
        if await self.repo.candidate_device(candidate_id) is None:
            raise NotFound("Receipt not found.")
        receipt = await self._receipt(candidate_id)
        if receipt is None:
            raise Conflict(
                "Review amount, currency, date and time and link an SMS phone first."
            )
        chosen = next(
            (
                sms
                for sms, _ in await self._options(receipt)
                if sms.event_id == event_id
            ),
            None,
        )
        if chosen is None:
            raise Conflict("That SMS cannot verify this receipt.")
        await self.repo.save(
            StoredVerification(
                candidate_id,
                VerificationStatus.VERIFIED,
                MatchMethod.MANUAL,
                chosen,
                1,
                actor_id,
                datetime.now(UTC),
            )
        )
        await self.uow.commit()
        return await self.detail(candidate_id)

    async def clear(self, candidate_id: UUID) -> dict[str, JsonValue]:
        if await self.repo.candidate_device(candidate_id) is None:
            raise NotFound("Receipt not found.")
        await self.repo.delete(candidate_id)
        await self.uow.commit()
        return await self.detail(candidate_id)


def _sms_matches(
    search: str,
    field: str,
    amount: str | None,
    sender: str | None,
    device: str | None,
) -> bool:
    """Search on Bank SMS: the amount, the sender, or the phone (never the
    message text, which stays admin-only)."""
    return (
        (field in ("all", "amount") and has_amount(amount, search))
        or (field in ("all", "name") and has_text(sender, search))
        or (field in ("all", "device") and has_text(device, search))
    )
