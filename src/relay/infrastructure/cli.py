import argparse
import asyncio
import copy
import getpass
import json
import os
import random
import re
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import and_, or_, select, update

from relay.application.auth import create_admin, disable_user
from relay.application.binaries import BinaryService
from relay.application.errors import ApplicationError
from relay.application.events import EventService
from relay.application.operations import OperationsService
from relay.application.processing import ProcessingService
from relay.application.receipts import InstaPayReceiptParser
from relay.application.training import TrainingDatasetService
from relay.domain.binary_objects import MAX_IMAGE_BYTES, BinaryRejected
from relay.domain.processing import ReceiptType, ReviewStatus
from relay.domain.review_trust import initial_resolution, reviewed_value
from relay.infrastructure.agent_models import InstallationRow
from relay.infrastructure.binary_models import BinaryObjectRow
from relay.infrastructure.config import Settings, load_settings
from relay.infrastructure.daily_report import send_daily_report
from relay.infrastructure.database import Database
from relay.infrastructure.dataset_store import FilesystemDatasetStore
from relay.infrastructure.datetime_utils import aware
from relay.infrastructure.event_models import RawEventRow
from relay.infrastructure.image_filter import clip_pass, clip_verdict
from relay.infrastructure.image_processing import PillowImagePreprocessor
from relay.infrastructure.instapay_adapter import InstaPayReceiptAdapter
from relay.infrastructure.object_storage import FilesystemObjectStorage
from relay.infrastructure.processing_models import ReceiptCandidateRow
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.security import Argon2Passwords
from relay.infrastructure.sms_verification_repository import (
    build_sms_verification_service,
)
from relay.infrastructure.tenancy import (
    MembershipRow,
    active_tenants,
    current_tenant,
    for_each_company,
)
from relay.infrastructure.tesseract_ocr import create_tesseract_provider

IMPORT_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MAX_IMPORT_FILES = 1000


def read_images(folder: Path) -> list[tuple[str, bytes]]:
    """Read candidate images up front; validation happens in the service."""
    if not folder.is_dir():
        raise ValueError("Import folder does not exist.")
    files = sorted(
        path
        for path in folder.iterdir()
        if path.is_file() and path.suffix.lower() in IMPORT_SUFFIXES
    )
    if len(files) > MAX_IMPORT_FILES:
        raise ValueError("Import at most 1000 images at a time.")
    return [
        (
            path.name,
            path.read_bytes() if path.stat().st_size <= MAX_IMAGE_BYTES else b"",
        )
        for path in files
    ]


async def import_images(
    uow: SqlUnitOfWork,
    settings: Settings,
    device_id: UUID,
    images: list[tuple[str, bytes]],
) -> dict[str, int]:
    installation_id = await uow.session.scalar(
        select(InstallationRow.id).where(
            InstallationRow.device_id == device_id,
            InstallationRow.revoked_at.is_(None),
        )
    )
    if installation_id is None:
        raise ValueError("Enrol the device before importing images.")
    service = BinaryService(
        uow,
        FilesystemObjectStorage(settings.object_storage_root),
        retention_days=settings.image_object_retention_days,
        transaction_retention_days=settings.transaction_retention_days,
        receipt_evidence_enabled=settings.receipt_evidence_enabled,
    )
    counts = {"imported": 0, "duplicate": 0, "rejected": 0}
    for name, data in images:
        try:
            counts[await service.import_image(device_id, installation_id, data)] += 1
        except BinaryRejected:
            counts["rejected"] += 1
            print(f"Rejected: {name}", file=sys.stderr)
    print(
        f"Imported {counts['imported']}, duplicates {counts['duplicate']}, "
        f"rejected {counts['rejected']}. Next: process-pending-images."
    )
    return counts


def _reopen(row: ReceiptCandidateRow, by: str, now: datetime) -> dict[str, Any]:
    """Move a machine-rejected image to Review; every field still needs a
    decision (or an independent check) before it counts."""
    resolution = initial_resolution(row.machine_result, supported_receipt=True)
    resolution["classification_resolved"] = True
    resolution["supported_layout"] = True
    resolution["reopened_by"] = by
    blocking = resolution.get("blocking_fields")
    if isinstance(blocking, list):
        resolution["blocking_fields"] = [
            item for item in blocking if item not in ("classification", "layout")
        ]
    row.receipt_type = ReceiptType.INSTAPAY_TRANSFER_RECEIPT.value
    row.review_status = ReviewStatus.NEEDS_REVIEW.value
    row.resolution_result = resolution
    row.updated_at = now
    return resolution


def _machine_only(row: ReceiptCandidateRow) -> bool:
    """No operator has decided anything on this receipt yet."""
    if row.reviewed_result is not None:
        return False
    fields = (row.resolution_result or {}).get("fields")
    return not any(
        isinstance(field, dict)
        and field.get("trust") in {"OPERATOR_CONFIRMED", "OPERATOR_CORRECTED"}
        for field in (fields.values() if isinstance(fields, dict) else ())
    )


TEXT_READER = "text_reader_v2"


# Every receipt prints an amount with cents or a clock time; the text reader
# turns food photos and paper into hundreds of random letters, but almost
# never into these.
_RECEIPT_NUMBER = re.compile(r"[0-9]+[.,][0-9]{2}|[0-9]{1,2}:[0-9]{2}")


def _receipt_like(result: dict[str, Any]) -> bool:
    """Anything that might be a receipt goes to Review; only a photo with
    no InstaPay name, reference, amount or success words and no printed
    amount or time is hidden. (A photo of a phone screen can read too
    poorly for the full receipt test.)"""
    if result.get("receipt"):
        return True
    found = result.get("found")
    found = found if isinstance(found, dict) else {}
    if any(found.get(key) for key in ("brand", "reference", "amount", "success")):
        return True
    text = re.sub(r"\s", "", str(result.get("text") or ""))
    return _RECEIPT_NUMBER.search(text) is not None


def _clear_non_receipt(row: ReceiptCandidateRow) -> bool:
    """A Review item nobody has touched where the text reader saw no receipt
    and nothing but the model's guess offers an amount or reference (the
    model guesses an amount even for a food photo)."""
    from relay.application.processing import UNREADABLE_EVIDENCE
    from relay.infrastructure import text_recheck

    machine = row.machine_result if isinstance(row.machine_result, dict) else {}
    evidence = machine.get("classification_evidence")
    if isinstance(evidence, list) and UNREADABLE_EVIDENCE in evidence:
        return False  # nothing could be read at all: a person looks at it
    read = machine.get(text_recheck.VERSION)
    if not isinstance(read, dict) or read.get("payment_request"):
        return False
    if _receipt_like(read) or not _machine_only(row):
        return False
    if _helper_receipt(_helper_read(row.machine_result)):
        return False  # PaddleOCR read a transfer the first reader missed
    fields = (row.resolution_result or {}).get("fields")
    fields = fields if isinstance(fields, dict) else {}
    return not any(
        _read_by_more_than_model(fields.get(name)) for name in ("amount", "reference")
    )


def _shop_invoice(row: ReceiptCandidateRow) -> bool:
    """An untouched Review item that either reader shows is a shop's bill."""
    from relay.infrastructure import text_recheck
    from relay.infrastructure.ppocr_reader import latest

    if not _machine_only(row):
        return False
    machine = row.machine_result if isinstance(row.machine_result, dict) else {}
    texts = [
        str(reading.get("text") or "")
        for reading in (machine.get(text_recheck.VERSION), latest(machine))
        if isinstance(reading, dict)
    ]
    return any(text_recheck.shop_invoice(text) for text in texts if text)


def _not_completed(row: ReceiptCandidateRow) -> bool:
    """An untouched Review item that either reader shows is a transfer that
    did not happen (error message, or the send form), with no success
    wording in either reading."""
    from relay.infrastructure import text_recheck

    if not _machine_only(row):
        return False
    machine = row.machine_result if isinstance(row.machine_result, dict) else {}
    texts = [
        str(reading.get("text") or "")
        for reading in (machine.get(text_recheck.VERSION), _helper_read(machine))
        if isinstance(reading, dict)
    ]
    joined = "\n".join(texts)
    return bool(joined.strip()) and text_recheck.not_completed(joined)


def _no_transfer(row: ReceiptCandidateRow) -> bool:
    """An untouched Review item that both readers read, with no sign of a
    money transfer in either (a photo of goods with a price tag). Waits for
    classic PaddleOCR: Tesseract alone reads phone photos too poorly."""
    from relay.infrastructure import text_recheck

    if not _machine_only(row):
        return False
    machine = row.machine_result if isinstance(row.machine_result, dict) else {}
    tesseract = machine.get(text_recheck.VERSION)
    helper = _helper_read(machine)
    if not isinstance(tesseract, dict) or helper is None:
        return False
    if tesseract.get("payment_request"):
        return False
    return not any(
        text_recheck.transfer_words(str(text))
        for text in (tesseract.get("text") or "", helper["text"])
    )


def _read_by_more_than_model(field: Any) -> bool:
    if not isinstance(field, dict) or not field.get("value"):
        return False
    candidates = field.get("candidates")
    sources = {
        candidate.get("source")
        for candidate in (candidates if isinstance(candidates, list) else ())
        if isinstance(candidate, dict)
    }
    return sources != {"model"}


async def hide_non_receipts(database: Database) -> int:
    """Take food photos, posters and notes out of Review."""
    from relay.infrastructure.set_aside import kept

    hidden = 0
    async with database.session() as session:
        rows = await session.scalars(
            select(ReceiptCandidateRow).where(
                ReceiptCandidateRow.review_status == ReviewStatus.NEEDS_REVIEW.value,
                ReceiptCandidateRow.hidden_reason.is_(None),
            )
        )
        for row in rows:
            if kept(row):
                continue  # a person brought it back from the Rejected page
            retry = (row.resolution_result or {}).get(RETRY_READ)
            if isinstance(retry, dict) and retry.get("state") != "failed":
                continue  # being read again for a waiting bank SMS
            # Reading again failed: the same rules as any photo decide.
            seen = clip_verdict(row.machine_result)
            if (
                seen == "not_receipt"
                and _machine_only(row)
                # PaddleOCR clearly reading a transfer wins (a photo of a
                # computer screen showing a receipt): no hide/unhide loop.
                and not _helper_receipt(_helper_read(row.machine_result))
            ):
                # A keyboard, a desktop, a shop bill, food: hidden even when
                # its text has numbers.
                row.hidden_reason = "not_a_receipt"
                hidden += 1
                continue
            if _not_completed(row):
                # An error screen or the send form: no money moved. Rejected,
                # with nothing suggested, so no amount is offered.
                resolution = copy.deepcopy(row.resolution_result or {})
                resolution["state"] = "REJECTED_OR_UNKNOWN_RECEIPT"
                resolution["blocking_fields"] = []
                resolution["rejected_reason"] = "not_completed"
                row.resolution_result = resolution
                row.review_status = ReviewStatus.REJECTED.value
                hidden += 1
            elif _clear_non_receipt(row) and not (
                # A receipt CLIP sees, read again for a waiting bank SMS and
                # still unreadable (blurry, cracked screen): a person reads
                # it; never hidden unseen.
                seen == "receipt"
                and isinstance(retry, dict)
                and retry.get("state") == "failed"
            ):
                row.hidden_reason = "not_a_receipt"
                hidden += 1
            elif _shop_invoice(row):
                # Its own reason: unhide_receipt_like must not bring it back
                # (a bill prints amounts, so it looks receipt-like).
                row.hidden_reason = "shop_invoice"
                hidden += 1
            elif _no_transfer(row):
                # Own reason too: a price tag prints an amount.
                row.hidden_reason = "no_transfer"
                hidden += 1
        await session.commit()
    if hidden:
        print(f"Hid {hidden} photos in Review that are not receipts.")
    return hidden


RETRY_READ = "retry_read"
RESCUE_REASONS = ("not_a_receipt", "no_transfer")


async def _mark_retry(
    database: Database,
    settings: Settings,
    candidate_id: UUID,
    device_id: UUID,
    folder_at: datetime,
    since: datetime | None,
) -> bool:
    """Queue a receipt in Review whose amount has no bank SMS to be read
    again (ppocr retry_pass) against the free bank SMS amounts of its day.
    Once only; nothing is queued when no SMS is free."""
    async with database.session() as session:
        amounts = await build_sms_verification_service(
            SqlUnitOfWork(session), settings
        ).free_amounts(device_id, candidate_id, folder_at, since)
    if not amounts:
        return False
    async with database.session() as session:
        row = await session.scalar(
            select(ReceiptCandidateRow)
            .where(ReceiptCandidateRow.id == candidate_id)
            .with_for_update()
        )
        if (
            row is None
            or not isinstance(row.resolution_result, dict)
            or RETRY_READ in row.resolution_result
        ):
            return False
        updated = copy.deepcopy(row.resolution_result)
        # No "hidden_as": it was never hidden, so it is never re-hidden or
        # reopened by the rescue steps.
        updated[RETRY_READ] = {
            "state": "pending",
            "for": "no_sms",
            "amounts": [f"{amount:.2f}" for amount in amounts],
            "at": datetime.now(UTC).isoformat(),
        }
        row.resolution_result = updated
        await session.commit()
    return True


async def pair_instapay(database: Database, settings: Settings, day: date) -> int:
    """One-off: InstaPay notifications of ``day`` kept apart from the bank
    SMS of the same transfer (same phone and amount, within the twin window)
    are folded into that SMS, which is then marked as seen by InstaPay too."""
    from relay.application.events import TWIN_WINDOW
    from relay.domain.events import INSTAPAY_SENDER
    from relay.domain.sms_verification import SmsDirection, parse_sms_payload
    from relay.infrastructure.event_repository import SqlEventRepository

    zone = ZoneInfo(settings.receipt_timezone)
    start = datetime(day.year, day.month, day.day, tzinfo=zone)
    end = start + timedelta(days=1)
    paired = 0
    async with database.session() as session:
        rows = (
            await session.execute(
                select(
                    RawEventRow.id,
                    RawEventRow.device_id,
                    RawEventRow.occurred_at,
                    RawEventRow.payload,
                    RawEventRow.metadata_json,
                )
                .where(
                    RawEventRow.collector == "sms",
                    RawEventRow.occurred_at >= start - TWIN_WINDOW,
                    RawEventRow.occurred_at < end + TWIN_WINDOW,
                )
                .order_by(RawEventRow.occurred_at)
            )
        ).all()

        def amount(payload: Any) -> Decimal | None:
            parsed = parse_sms_payload(payload)
            ok = parsed is not None and parsed.direction == SmsDirection.IN
            return parsed.amount if parsed is not None and ok else None

        def sender(payload: Any) -> str:
            return str(payload.get("sender")) if isinstance(payload, dict) else ""

        banks = [
            row
            for row in rows
            if sender(row.payload) != INSTAPAY_SENDER
            and not (row.metadata_json or {}).get("instapay_seen")
            and amount(row.payload) is not None
        ]
        events = SqlEventRepository(session)
        for notice in rows:
            value = amount(notice.payload)
            if (
                sender(notice.payload) != INSTAPAY_SENDER
                or value is None
                or not start <= notice.occurred_at < end
            ):
                continue
            near = [
                bank
                for bank in banks
                if bank.device_id == notice.device_id
                and amount(bank.payload) == value
                and abs(bank.occurred_at - notice.occurred_at) <= TWIN_WINDOW
            ]
            if not near:
                continue
            bank = min(near, key=lambda one: abs(one.occurred_at - notice.occurred_at))
            banks.remove(bank)
            await events.mark_instapay_seen(bank.id)
            await events.replace_sms(notice.id, bank.id)
            paired += 1
        await session.commit()
    return paired


def _sent_elsewhere(machine: Any, owner: tuple[str, str | None] | None) -> bool:
    """A reading names another recipient (another phone printed) and none
    names the shop: the transfer went to someone else, rightly rejected."""
    from relay.infrastructure.ppocr_reader import latest
    from relay.infrastructure.text_recheck import VERSION, recipient_check

    if not owner or not isinstance(machine, dict):
        return False
    texts = [
        str(read.get("text") or "")
        for read in (latest(machine), machine.get(VERSION))
        if isinstance(read, dict) and read.get("text")
    ]
    verdicts = {recipient_check(text, owner[0], owner[1], True) for text in texts}
    return "different" in verdicts and "match" not in verdicts


async def rescue_hidden(
    database: Database, settings: Settings, day: date | None = None
) -> int:
    """Photos hidden as "not a receipt" or "no transfer" while a bank SMS of
    the same day (or the evening before) is still unclaimed: probably a
    blurry or sideways receipt. They come back to Review, marked to be read
    again (rotated, cropped, enhanced) by the PaddleOCR container; if that
    fails they stay in Review, never hidden. ``day``: only photos of that
    local day (a one-off fix); otherwise photos of the last day and a half."""
    from relay.infrastructure.email_settings import recipient

    zone = ZoneInfo(settings.receipt_timezone)
    async with database.session() as session:
        statement = (
            select(
                ReceiptCandidateRow.id,
                ReceiptCandidateRow.device_id,
                RawEventRow.occurred_at,
            )
            .join(RawEventRow, RawEventRow.id == ReceiptCandidateRow.raw_event_id)
            .where(
                ReceiptCandidateRow.hidden_reason.in_(RESCUE_REASONS),
                ReceiptCandidateRow.review_status.in_(
                    (ReviewStatus.NEEDS_REVIEW.value, ReviewStatus.REJECTED.value)
                ),
            )
        )
        if day is not None:
            start = datetime(day.year, day.month, day.day, tzinfo=zone)
            statement = statement.where(
                RawEventRow.occurred_at >= start,
                RawEventRow.occurred_at < start + timedelta(days=1),
            )
        else:
            statement = statement.where(
                RawEventRow.occurred_at >= datetime.now(UTC) - timedelta(hours=36)
            )
        found = (await session.execute(statement)).all()
        owner = await recipient(session)
    rescued = 0
    for candidate_id, device_id, folder_at in found:
        moment = aware(folder_at)
        local = moment.astimezone(zone).date()
        midnight = datetime(local.year, local.month, local.day, tzinfo=zone)
        since = moment - EVENING_BEFORE
        async with database.session() as session:
            amounts = await build_sms_verification_service(
                SqlUnitOfWork(session), settings
            ).free_amounts(
                device_id, candidate_id, moment, since if since < midnight else None
            )
        if not amounts:
            continue
        async with database.session() as session:
            current = await session.scalar(
                select(ReceiptCandidateRow)
                .where(ReceiptCandidateRow.id == candidate_id)
                .with_for_update()
            )
            if (
                current is None
                or current.hidden_reason not in RESCUE_REASONS
                or isinstance((current.resolution_result or {}).get(RETRY_READ), dict)
                or not _machine_only(current)
                or clip_verdict(current.machine_result) == "not_receipt"
                or _sent_elsewhere(current.machine_result, owner)
            ):
                continue  # a person decided on it, or it was read again already
            marked = {
                "state": "pending",
                "hidden_as": current.hidden_reason,
                "amounts": [f"{amount:.2f}" for amount in amounts],
                "at": datetime.now(UTC).isoformat(),
            }
            # Back in Review as a receipt to decide (its fields open), so a
            # bank SMS can confirm it; not only unhidden.
            updated = _reopen(current, "retry_read", datetime.now(UTC))
            updated[RETRY_READ] = marked
            current.resolution_result = updated
            current.hidden_reason = None
            await session.commit()
        rescued += 1
    if rescued:
        print(f"Brought back {rescued} hidden photos a bank SMS may prove.")
    return rescued


async def shift_corrections(settings: Settings, database: Database) -> int:
    from relay.infrastructure.shift_corrections import check

    return await check(settings, database)


async def auto_close_shift(database: Database, settings: Settings) -> bool:
    """Close each branch's open shift at the time set for that branch, and
    email its report in the company's report language."""
    from datetime import time as clock

    from relay.infrastructure.company_settings import day_end
    from relay.infrastructure.daily_report import send_shift_report
    from relay.infrastructure.email_settings import shift_close
    from relay.infrastructure.shifts import as_dict, close_when_due
    from relay.infrastructure.tenancy import branches_of

    zone = ZoneInfo(settings.receipt_timezone)
    async with database.session() as session:
        companies = await active_tenants(session)
    closed_any = False
    for company in companies:
        async with database.session(company) as session:
            branches = [row.id for row in await branches_of(session) if row.active]
            # By date: every branch's day closes at the day's end, always.
            ends = await day_end(session, company)
        for branch in branches:
            async with database.session(company) as session:
                at, on, language = await shift_close(session, branch)
                if ends is not None:
                    at, on = ends, True
                if not at or not on:
                    continue  # no time, or switched off (the time stays saved)
                hour, minute = (int(part) for part in at.split(":"))
                done = await close_when_due(session, zone, clock(hour, minute), branch)
            if done is None:
                continue
            closed, _ = done
            closed_any = True
            print(f"Closed shift {closed.number} automatically at {at}.", flush=True)
            try:
                await send_shift_report(settings, as_dict(closed), language)
            except Exception as error:  # noqa: BLE001 - the close stands; mail may fail
                print(f"Shift report not sent ({type(error).__name__}).", flush=True)
    return closed_any


async def reopen_rescued(database: Database) -> int:
    """Photos brought back before rescue_hidden reopened them: unhidden but
    still a machine-rejected record, so confirming their fields failed ("no
    active evidence exception"). Reopened the same way, keeping the mark."""
    reopened = 0
    async with database.session() as session:
        rows = await session.scalars(
            select(ReceiptCandidateRow)
            .where(
                ReceiptCandidateRow.hidden_reason.is_(None),
                ReceiptCandidateRow.review_status == ReviewStatus.NEEDS_REVIEW.value,
                ReceiptCandidateRow.resolution_result[RETRY_READ]["state"]
                .as_string()
                .is_not(None),
            )
            .with_for_update()
        )
        for row in rows:
            resolution = row.resolution_result or {}
            if "reopened_by" in resolution or not _machine_only(row):
                continue
            marked = resolution.get(RETRY_READ)
            if isinstance(marked, dict) and marked.get("for") == "no_sms":
                continue  # read again from Review: never hidden
            updated = _reopen(row, "retry_read", datetime.now(UTC))
            updated[RETRY_READ] = marked
            row.resolution_result = updated
            reopened += 1
        await session.commit()
    if reopened:
        print(f"Reopened {reopened} brought-back photos for confirming.")
    return reopened


async def rehide_failed(database: Database) -> int:
    """Photos brought back for a waiting bank SMS that reading again could not
    read, and that CLIP sees are not receipts: hidden again as before."""
    hidden = 0
    async with database.session() as session:
        rows = await session.scalars(
            select(ReceiptCandidateRow)
            .where(
                ReceiptCandidateRow.hidden_reason.is_(None),
                ReceiptCandidateRow.review_status == ReviewStatus.NEEDS_REVIEW.value,
                ReceiptCandidateRow.resolution_result[RETRY_READ]["state"]
                .as_string()
                .in_(("failed",)),
            )
            .with_for_update()
        )
        for row in rows:
            if clip_verdict(row.machine_result) != "not_receipt" or not (
                _machine_only(row)
            ):
                continue
            was = (row.resolution_result or {}).get(RETRY_READ) or {}
            if was.get("for") == "no_sms":
                continue  # read again from Review: it was never hidden
            row.hidden_reason = str(was.get("hidden_as") or "not_a_receipt")
            hidden += 1
        await session.commit()
    if hidden:
        print(f"Hid again {hidden} photos CLIP sees are not receipts.")
    return hidden


async def review_unreadable(database: Database) -> int:
    """Photos the first reader rejected because it could read nothing go to
    Review instead: a person can often read what the machine could not.
    Not error screens, payment requests, copies, or anything a person
    already decided; clear non-receipts are hidden again by the next step."""
    from relay.infrastructure import text_recheck

    moved = 0
    async with database.session() as session:
        rows = await session.scalars(
            select(ReceiptCandidateRow)
            .where(
                ReceiptCandidateRow.review_status == ReviewStatus.REJECTED.value,
                ReceiptCandidateRow.hidden_reason.is_(None),
            )
            .with_for_update()
        )
        now = datetime.now(UTC)
        for row in rows:
            resolution = row.resolution_result
            resolution = resolution if isinstance(resolution, dict) else {}
            read = (row.machine_result or {}).get(text_recheck.VERSION)
            read = read if isinstance(read, dict) else {}
            if (
                resolution.get("rejected_reason")
                or not _machine_only(row)
                or read.get("failed")
                or read.get("payment_request")
            ):
                continue
            reopened = _reopen(row, "unreadable", now)
            row.resolution_result = reopened | {"unreadable": True}
            moved += 1
        await session.commit()
    if moved:
        print(f"Moved {moved} unreadable photos from Rejected to Review.")
    return moved


async def unhide_receipt_like(database: Database) -> int:
    """Bring back photos hidden by the stricter rule that came before."""
    from relay.infrastructure import text_recheck

    restored = 0
    async with database.session() as session:
        rows = await session.scalars(
            select(ReceiptCandidateRow).where(
                ReceiptCandidateRow.hidden_reason == "not_a_receipt"
            )
        )
        now = datetime.now(UTC)
        for row in rows:
            read = (row.machine_result or {}).get(text_recheck.VERSION)
            if clip_verdict(row.machine_result) == "not_receipt":
                continue  # CLIP sees no receipt; loose text signs do not win
            if not isinstance(read, dict) or not _receipt_like(read):
                continue
            row.hidden_reason = None
            if row.review_status == ReviewStatus.REJECTED.value and _machine_only(row):
                row.resolution_result = _reopen(row, text_recheck.VERSION, now)
            restored += 1
        await session.commit()
    if restored:
        print(f"Brought back {restored} hidden photos that may be receipts.")
    return restored


def _suggest_missing(
    resolution: dict[str, Any],
    values: dict[str, str],
    reader: str = TEXT_READER,
    bank_reference: bool = False,
) -> int:
    """Offer text readings only for fields nothing has suggested yet."""
    fields = resolution.get("fields")
    if not isinstance(fields, dict):
        return 0
    empty = {
        name: value
        for name, value in values.items()
        if isinstance(fields.get(name), dict) and fields[name].get("value") is None
    }
    applied, _ = apply_suggestions(resolution, empty, reader, "text", bank_reference)
    return applied


def _suggest_text(resolution: dict[str, Any], result: dict[str, Any]) -> int:
    """Text readings for a resolution. A photo of a bank SMS has no receipt
    layout, so its message replaces what the layout reader guessed."""
    values = result.get("values") or {}
    if result.get("sms_photo"):
        applied, _ = apply_suggestions(
            resolution, values, TEXT_READER, "text", bank_reference=True
        )
        return applied
    return _suggest_missing(resolution, values)


HELPER_READER = "ppocr_helper_v1"


def _helper_read(machine: Any) -> dict[str, Any] | None:
    """The classic PaddleOCR reading as the text reader sees it, or None
    until PP-OCR has read the receipt (or when its reading failed)."""
    from relay.infrastructure.ppocr_reader import latest
    from relay.infrastructure.text_recheck import single

    reading = latest(machine)
    if reading is None:
        return None
    read = single(str(reading["text"]))
    latin = reading.get("latin")
    if isinstance(latin, str) and latin.strip():
        read["latin"] = latin
    return read


def _paddle_amount(text: str, latin: str | None) -> str | None:
    """PaddleOCR's amount: from its Latin recognizer's lines first (digits
    are its strength; the Arabic one can drop a digit), else from both."""
    from relay.infrastructure.text_recheck import (
        VERSION,
        bank_app_amount,
        bank_value_amount,
        bare_amount,
        single,
    )

    if latin:
        amount = _text_amount({VERSION: single(latin)})
        if amount is not None:
            return amount
    amount = _text_amount({VERSION: single(text)})
    if amount is not None:
        return amount
    # "571" alone on its line: the red currency beside it was not read.
    # A bank app's transfer screen: "1,096" with the currency elsewhere, or
    # an IPN transfer's "3000 القيمه".
    return (
        bare_amount(latin or "")
        or bare_amount(text)
        or bank_app_amount(text)
        or bank_value_amount(text)
    )


def _piaster_amount(read: Any) -> str | None:
    """total - fee with piasters in a reading's text, if any (see
    text_recheck.transfer_with_piasters)."""
    from relay.infrastructure.text_recheck import amounts, transfer_with_piasters

    if not isinstance(read, dict):
        return None
    found = amounts(str(read.get("text") or ""))
    latin = read.get("latin")
    if isinstance(latin, str):
        found |= amounts(latin)
    return transfer_with_piasters(found)


def _helper_amount(helper: dict[str, Any] | None) -> str | None:
    if helper is None:
        return None
    return _paddle_amount(str(helper.get("text") or ""), helper.get("latin"))


def _helper_receipt(helper: dict[str, Any] | None) -> bool:
    """Classic PaddleOCR clearly read a money transfer."""
    from relay.infrastructure.text_recheck import not_completed, transfer_words

    text = str((helper or {}).get("text") or "")
    return bool(
        helper is not None
        and helper.get("receipt")
        and not helper.get("payment_request")
        and not helper.get("failed")
        and transfer_words(text)
        and not not_completed(text)
    )


async def helper_reopen(database: Database) -> int:
    """Bring back to Review what the first reader rejected or hid as "not a
    receipt" when classic PaddleOCR clearly reads a money transfer (photos of
    a phone screen, dark photos). Receipts a person decided on stay as they
    are. The values PaddleOCR read are offered as suggestions."""
    from relay.infrastructure.ppocr_reader import KEYS as PPOCR_KEYS

    async with database.session() as session:
        ids = (
            await session.scalars(
                select(ReceiptCandidateRow.id).where(
                    or_(
                        ReceiptCandidateRow.review_status
                        == ReviewStatus.REJECTED.value,
                        ReceiptCandidateRow.hidden_reason == "not_a_receipt",
                    ),
                    or_(
                        *(
                            ReceiptCandidateRow.machine_result[key]
                            .as_string()
                            .is_not(None)
                            for key in PPOCR_KEYS
                        )
                    ),
                )
            )
        ).all()
    reopened = 0
    for candidate_id in ids:
        async with database.session() as session:
            row = await session.scalar(
                select(ReceiptCandidateRow)
                .where(ReceiptCandidateRow.id == candidate_id)
                .with_for_update()
            )
            if row is None or not _machine_only(row):
                continue
            resolution_now = row.resolution_result or {}
            if resolution_now.get("rejected_reason") in (
                "payment_request",
                "not_completed",
            ):
                continue  # rejected for what it shows, not for being unread
            helper = _helper_read(row.machine_result)
            if not _helper_receipt(helper):
                continue
            assert helper is not None
            now = datetime.now(UTC)
            row.hidden_reason = None
            if row.review_status == ReviewStatus.REJECTED.value:
                resolution = _reopen(row, HELPER_READER, now)
            else:
                resolution = copy.deepcopy(row.resolution_result or {})
            values = {
                name: value
                for name, value in (helper.get("values") or {}).items()
                if name not in ("amount", "currency")
            }
            amount = _helper_amount(helper)
            if amount is not None:
                values |= {"amount": amount, "currency": "EGP"}
            if resolution.get("reopened_by") == HELPER_READER:
                # The rejected first reading is not worth keeping.
                apply_suggestions(resolution, values, HELPER_READER, "text")
            else:
                _suggest_missing(resolution, values, HELPER_READER)
            row.resolution_result = resolution
            row.updated_at = now
            await session.commit()
            reopened += 1
    if reopened:
        print(f"PaddleOCR brought {reopened} rejected receipts back to Review.")
    return reopened


def _paddle_fields(resolution: Any) -> set[str]:
    """Fields whose current suggestion came from classic PaddleOCR."""
    fields = resolution.get("fields") if isinstance(resolution, dict) else None
    found: set[str] = set()
    for name, field in (fields.items() if isinstance(fields, dict) else ()):
        listed = field.get("candidates") if isinstance(field, dict) else None
        if (
            isinstance(listed, list)
            and len(listed) == 1
            and isinstance(listed[0], dict)
            and listed[0].get("adapter") == HELPER_READER
        ):
            found.add(name)
    return found


async def helper_suggest(database: Database) -> int:
    """Classic PaddleOCR is the first reader: its amount, reference, date and
    time replace the other readers' suggestions on receipts waiting for
    review (once per reading; operator decisions stay). The other readers
    fill only what it could not read."""
    from relay.infrastructure.ppocr_reader import KEYS as PPOCR_KEYS
    from relay.infrastructure.ppocr_reader import latest_version

    async with database.session() as session:
        ids = (
            await session.scalars(
                select(ReceiptCandidateRow.id).where(
                    ReceiptCandidateRow.hidden_reason.is_(None),
                    ReceiptCandidateRow.review_status
                    == ReviewStatus.NEEDS_REVIEW.value,
                    or_(
                        *(
                            ReceiptCandidateRow.machine_result[key]
                            .as_string()
                            .is_not(None)
                            for key in PPOCR_KEYS
                        )
                    ),
                )
            )
        ).all()
    filled = 0
    for candidate_id in ids:
        async with database.session() as session:
            row = await session.scalar(
                select(ReceiptCandidateRow)
                .where(ReceiptCandidateRow.id == candidate_id)
                .with_for_update()
            )
            if (
                row is None
                or not isinstance(row.resolution_result, dict)
                or not _machine_only(row)
            ):
                continue
            used = latest_version(row.machine_result)
            if used is None or row.resolution_result.get("primary_reader") == used:
                continue  # applied once per reading
            helper = _helper_read(row.machine_result)
            if helper is None:
                continue
            values = {
                name: value
                for name, value in (helper.get("values") or {}).items()
                if name not in ("amount", "currency")
            }
            amount = _helper_amount(helper)
            if amount is not None:
                values |= {"amount": amount, "currency": "EGP"}
            resolution = copy.deepcopy(row.resolution_result)
            apply_suggestions(resolution, values, HELPER_READER, "text")
            resolution["primary_reader"] = used
            row.resolution_result = resolution
            row.updated_at = datetime.now(UTC)
            await session.commit()
            filled += 1
    if filled:
        print(f"PaddleOCR set the values of {filled} receipts.")
    return filled


async def text_pass(
    database: Database,
    storage: FilesystemObjectStorage,
    provider: Any,
    languages: tuple[str, ...],
    limit: int,
) -> dict[str, int]:
    """Read each new receipt image once as enlarged plain text.

    - A payment request (it moves no money) is rejected and labelled.
    - An image the layout matcher rejected that reads like a receipt goes to
      Review with the reference, date and time offered as suggestions.
    - A rejected image that is not a receipt at all (a photo of food, a
      screenshot) is hidden from Transactions, Review and the dashboard.
    - The text is kept so the bank SMS check can see sender and recipient.
    """
    from relay.infrastructure import text_recheck

    counts = {"read": 0, "reopened": 0, "requests": 0, "hidden": 0}
    async with database.session() as session:
        rows = (
            await session.execute(
                select(ReceiptCandidateRow.id, BinaryObjectRow.storage_key)
                .join(
                    BinaryObjectRow, BinaryObjectRow.id == ReceiptCandidateRow.object_id
                )
                .where(
                    ReceiptCandidateRow.hidden_reason.is_(None),
                    # Not read yet. (Operator decisions are checked per row: an
                    # empty reviewed_result is stored as JSON null, not NULL.)
                    ReceiptCandidateRow.machine_result[text_recheck.VERSION]
                    .as_string()
                    .is_(None),
                    # Machine-rejected of any type: the layout reader can call
                    # a clear InstaPay receipt unknown or failed.
                    ReceiptCandidateRow.review_status.in_(
                        (ReviewStatus.NEEDS_REVIEW.value, ReviewStatus.REJECTED.value)
                    ),
                )
                .order_by(ReceiptCandidateRow.created_at.desc())
            )
        ).all()
    for candidate_id, storage_key in rows:
        if counts["read"] >= limit:
            break
        async with database.session() as session:
            row = await session.scalar(
                select(ReceiptCandidateRow)
                .where(ReceiptCandidateRow.id == candidate_id)
                .with_for_update()
            )
            if (
                row is None
                or not isinstance(row.machine_result, dict)
                or text_recheck.VERSION in row.machine_result
                or not _machine_only(row)
            ):
                continue
            try:
                data = storage.read(storage_key, MAX_IMAGE_BYTES)
                result = await asyncio.to_thread(
                    text_recheck.assess, data, provider, languages
                )
            except Exception as error:  # noqa: BLE001 - one bad image, not the batch
                print(f"Could not read {candidate_id} as text: {type(error).__name__}")
                continue
            now = datetime.now(UTC)
            machine = copy.deepcopy(row.machine_result)
            machine[text_recheck.VERSION] = {
                key: result.get(key)
                for key in (
                    "receipt",
                    "payment_request",
                    "failed",
                    "found",
                    "sender",
                    "parties",
                    "values",
                    "text",
                    "sms_photo",
                )
            } | {"at": now.isoformat()}
            row.machine_result = machine
            row.updated_at = now
            counts["read"] += 1
            rejected = row.review_status == ReviewStatus.REJECTED.value
            if result["payment_request"]:
                resolution = copy.deepcopy(row.resolution_result or {})
                resolution["state"] = "REJECTED_OR_UNKNOWN_RECEIPT"
                resolution["blocking_fields"] = []
                resolution["rejected_reason"] = "payment_request"
                row.resolution_result = resolution
                row.review_status = ReviewStatus.REJECTED.value
                counts["requests"] += 1
            elif rejected and _receipt_like(result) and not result.get("failed"):
                resolution = _reopen(row, text_recheck.VERSION, now)
                _suggest_text(resolution, result)
                row.resolution_result = resolution
                counts["reopened"] += 1
            elif (
                rejected
                and not _receipt_like(result)
                and row.receipt_type == ReceiptType.UNKNOWN_RECEIPT.value
            ):
                row.hidden_reason = "not_a_receipt"
                counts["hidden"] += 1
            elif isinstance(row.resolution_result, dict):
                resolution = copy.deepcopy(row.resolution_result)
                if _suggest_text(resolution, result):
                    row.resolution_result = resolution
            await session.commit()
    if counts["read"]:
        print(
            f"Read {counts['read']} images as text: {counts['reopened']} moved to "
            f"Review, {counts['requests']} payment requests rejected, "
            f"{counts['hidden']} non-receipt photos hidden."
        )
    return counts


# Marks a text reading done with the current bank-SMS photo rules (7: the
# instant-transfer SMS, "تم تنفيذ تحويل ... بمبلغ 387 جم").
SMS_READ = 7


def _apply_sms(
    resolution: dict[str, Any],
    tesseract: dict[str, str] | None,
    paddle: dict[str, str] | None,
) -> int:
    """A bank SMS photo's values on a resolution: classic PaddleOCR's first
    (far fewer misread digits), Tesseract's for what PaddleOCR did not read.
    Both replace machine guesses; decisions stay."""
    applied = 0
    rest = {
        name: value
        for name, value in (tesseract or {}).items()
        if name not in (paddle or {})
    }
    if rest:
        applied += apply_suggestions(
            resolution, rest, TEXT_READER, "text", bank_reference=True
        )[0]
    if paddle:
        applied += apply_suggestions(
            resolution, paddle, HELPER_READER, "text", bank_reference=True
        )[0]
    return applied


async def sms_photo_backfill(database: Database) -> dict[str, int]:
    """Bank SMS photos, from the text already kept (no new OCR): each image
    is checked once under the current rules, and once more when classic
    PaddleOCR has read it (its values come first). Only an image whose text
    is a bank SMS changes; every other image just gets the "checked" marks.
    """
    from relay.infrastructure import ppocr_reader, text_recheck

    counts = {"checked": 0, "found": 0, "reopened": 0}
    machine_json = ReceiptCandidateRow.machine_result
    reading = machine_json[text_recheck.VERSION]
    checked = machine_json[(text_recheck.VERSION, "sms_read")].as_integer()
    paddle_seen = machine_json[(text_recheck.VERSION, "sms_paddle")].as_string()
    paddle_read = or_(
        *(machine_json[key].as_string().is_not(None) for key in ppocr_reader.KEYS)
    )
    async with database.session() as session:
        ids = list(
            await session.scalars(
                select(ReceiptCandidateRow.id)
                .where(
                    reading.as_string().is_not(None),
                    or_(
                        checked.is_(None),
                        checked < SMS_READ,
                        and_(paddle_seen.is_(None), paddle_read),
                    ),
                    or_(
                        ReceiptCandidateRow.hidden_reason.is_(None),
                        ReceiptCandidateRow.hidden_reason == "not_a_receipt",
                    ),
                )
                .limit(500)
            )
        )
    for candidate_id in ids:
        async with database.session() as session:
            row = await session.scalar(
                select(ReceiptCandidateRow)
                .where(ReceiptCandidateRow.id == candidate_id)
                .with_for_update()
            )
            if row is None or not isinstance(row.machine_result, dict):
                continue
            machine = copy.deepcopy(row.machine_result)
            read = machine.get(text_recheck.VERSION)
            if not isinstance(read, dict):
                continue
            paddle_reading = ppocr_reader.latest(machine)
            paddle_known = any(key in machine for key in ppocr_reader.KEYS)
            if read.get("sms_read") == SMS_READ and (
                read.get("sms_paddle") or not paddle_known
            ):
                continue
            counts["checked"] += 1
            text = str(read.get("text") or "")
            paddle_text = str((paddle_reading or {}).get("text") or "")
            tesseract = text_recheck.sms_photo(text)
            paddle = text_recheck.sms_photo(paddle_text) if paddle_text else None
            found = paddle or tesseract
            read["sms_photo"] = found is not None
            read["sms_read"] = SMS_READ
            if paddle_known:
                read["sms_paddle"] = True
            if found is not None:
                counts["found"] += 1
                read["values"] = {
                    **(read.get("values") or {}),
                    **(tesseract or {}),
                    **(paddle or {}),
                }
                read["parties"] = (
                    text_recheck.sms_parties(paddle_text)
                    or text_recheck.sms_parties(text)
                    or {}
                )
                read["receipt"] = True
            row.machine_result = machine
            now = datetime.now(UTC)
            open_to_change = row.review_status in (
                ReviewStatus.NEEDS_REVIEW.value,
                ReviewStatus.REJECTED.value,
            )
            if found is not None and open_to_change and _machine_only(row):
                if row.hidden_reason == "not_a_receipt":
                    row.hidden_reason = None
                    row.review_status = ReviewStatus.REJECTED.value
                if row.review_status == ReviewStatus.REJECTED.value:
                    # The layout reader found nothing usable: the SMS values.
                    resolution = _reopen(row, text_recheck.VERSION, now)
                    _apply_sms(resolution, tesseract, paddle)
                    row.resolution_result = resolution
                    counts["reopened"] += 1
                elif isinstance(row.resolution_result, dict):
                    # Already in Review: the SMS's own values (decisions stay).
                    resolution = copy.deepcopy(row.resolution_result)
                    if _apply_sms(resolution, tesseract, paddle):
                        row.resolution_result = resolution
                row.updated_at = now
            await session.commit()
    if counts["found"]:
        print(
            f"Bank SMS photos checked: {counts['found']} "
            f"({counts['reopened']} moved to Review).",
            flush=True,
        )
    return counts


async def reopen_rejected(uow: SqlUnitOfWork, device_id: UUID | None) -> int:
    """Send receipts the reader could not classify back to manual review.

    The operator asserts they are InstaPay receipts; every critical field then
    needs an operator decision, exactly like any other receipt under review.
    """
    query = select(ReceiptCandidateRow).where(
        ReceiptCandidateRow.review_status == ReviewStatus.REJECTED.value,
        ReceiptCandidateRow.receipt_type == ReceiptType.UNKNOWN_RECEIPT.value,
    )
    if device_id is not None:
        query = query.where(ReceiptCandidateRow.device_id == device_id)
    now = datetime.now(UTC)
    # An operator's own rejection is kept; only machine rejections reopen.
    rows = [
        row
        for row in await uow.session.scalars(query.with_for_update())
        if row.reviewed_result is None
    ]
    for row in rows:
        _reopen(row, "operator_cli", now)
    await uow.commit()
    print(f"Reopened {len(rows)} receipts for review.")
    return len(rows)


PREFILL_FIELDS = ("amount", "currency", "reference_number", "date", "time")


def apply_suggestions(
    resolution: dict[str, Any],
    values: dict[str, Any],
    adapter_name: str,
    kind: str,
    bank_reference: bool = False,
) -> tuple[int, int]:
    """Set one machine-only suggestion per field on a resolution (in place).

    Returns (fields set, values skipped as invalid). Operator decisions stay.
    ``bank_reference``: the values come from a bank SMS, whose reference is
    the bank's (FT...), not the 12-digit InstaPay one the layout expects.
    """
    from relay.application.errors import Conflict
    from relay.application.processing import _exception_value

    fields = resolution.get("fields")
    if not isinstance(fields, dict):
        return 0, 0
    adapter = resolution.get("adapter")
    applied = skipped = 0
    for name in PREFILL_FIELDS:
        raw = values.get(name)
        field = fields.get(name)
        if not isinstance(raw, str) or not isinstance(field, dict):
            continue
        if field.get("trust") in {"OPERATOR_CONFIRMED", "OPERATOR_CORRECTED"}:
            continue
        if field.get("reason") == "operator_unavailable":
            continue
        try:
            checked_as = adapter if isinstance(adapter, str) else None
            if bank_reference and name == "reference_number":
                checked_as = None
            value = _exception_value(name, raw, adapter=checked_as)
        except Conflict:
            skipped += 1
            continue
        previous = field.get("candidates")
        if isinstance(previous, list) and previous:
            field.setdefault("candidates_before_prefill", previous)
        field.update(
            value=value,
            trust="MACHINE_ONLY",
            candidates=[
                {
                    "field": name,
                    "value": value,
                    "normalized_value": value,
                    "original_text": raw,
                    "source": kind,
                    "adapter": adapter_name,
                    "adapter_version": "v1",
                }
            ],
        )
        applied += 1
    return applied, skipped


async def model_suggest(
    database: Database,
    storage: FilesystemObjectStorage,
    reader: Any,
    limit: int,
) -> dict[str, int]:
    """Read receipts waiting for review with the trained model, once each,
    and offer its readings as suggestions."""
    counts = {"receipts": 0, "fields": 0, "failed": 0}
    async with database.session() as session:
        rows = (
            await session.execute(
                select(ReceiptCandidateRow.id, BinaryObjectRow.storage_key)
                .join(
                    BinaryObjectRow, BinaryObjectRow.id == ReceiptCandidateRow.object_id
                )
                .where(
                    ReceiptCandidateRow.review_status == ReviewStatus.NEEDS_REVIEW.value
                )
                .order_by(ReceiptCandidateRow.created_at)
            )
        ).all()
    for candidate_id, storage_key in rows:
        if counts["receipts"] + counts["failed"] >= limit:
            break
        async with database.session() as session:
            row = await session.scalar(
                select(ReceiptCandidateRow)
                .where(ReceiptCandidateRow.id == candidate_id)
                .with_for_update()
            )
            if row is None or not isinstance(row.resolution_result, dict):
                continue
            if "model_reader" in row.resolution_result:
                continue
            resolution = copy.deepcopy(row.resolution_result)
            try:
                values = reader.read(storage.read(storage_key, MAX_IMAGE_BYTES))
            except (
                Exception
            ) as error:  # noqa: BLE001 - one bad image must not stop the batch
                counts["failed"] += 1
                values = {}
                print(f"Could not read {candidate_id}: {type(error).__name__}")
            # Classic PaddleOCR leads: the model fills only what it left.
            values = {
                name: value
                for name, value in values.items()
                if name not in _paddle_fields(resolution)
            }
            applied, _ = apply_suggestions(resolution, values, reader.version, "model")
            resolution["model_reader"] = {
                "version": reader.version,
                "read_at": datetime.now(UTC).isoformat(),
                "fields": applied,
            }
            row.resolution_result = resolution
            row.updated_at = datetime.now(UTC)
            await session.commit()
            counts["receipts"] += 1
            counts["fields"] += applied
    print(
        f"Model read {counts['receipts']} receipts, suggested {counts['fields']} "
        f"fields; {counts['failed']} failed."
    )
    return counts


AUTO_REASONS = {
    "sms_day": "auto-confirmed: a bank SMS with this amount arrived the same day",
    "sms_restore": "brought back from Rejected and confirmed by its bank SMS",
}


def model_values(
    resolution: dict[str, Any],
    names: tuple[str, ...] | None = None,
    sources: tuple[str, ...] = ("model", "text"),
) -> dict[str, str] | None:
    """The model's reading of the named key fields (all five by default), if
    each is still a machine-only suggestion from the model and passes the
    sanity checks."""
    from relay.domain.evidence import CRITICAL_FIELDS
    from relay.infrastructure.donut_reader import plausible

    fields = resolution.get("fields")
    if not isinstance(fields, dict):
        return None
    values: dict[str, str] = {}
    for name in names or CRITICAL_FIELDS:
        field = fields.get(name)
        if not isinstance(field, dict) or field.get("trust") != "MACHINE_ONLY":
            return None
        if field.get("reason") == "operator_unavailable":
            return None
        listed = field.get("candidates")
        if not (
            isinstance(listed, list)
            and len(listed) == 1
            and isinstance(listed[0], dict)
            and listed[0].get("source") in sources
        ):
            return None
        value = field.get("value")
        if not isinstance(value, str) or plausible(name, value) != value:
            return None
        values[name] = value
    return values


async def _tag(
    database: Database,
    candidate_id: UUID,
    key: str,
    value: dict[str, Any],
    touch: bool = True,
) -> None:
    async with database.session() as session:
        row = await session.scalar(
            select(ReceiptCandidateRow)
            .where(ReceiptCandidateRow.id == candidate_id)
            .with_for_update()
        )
        if row is None or not isinstance(row.resolution_result, dict):
            return
        tagged = copy.deepcopy(row.resolution_result)
        tagged[key] = value | {"at": datetime.now(UTC).isoformat()}
        row.resolution_result = tagged
        if touch:
            row.updated_at = datetime.now(UTC)
        await session.commit()


async def _untag(database: Database, candidate_id: UUID, key: str) -> None:
    async with database.session() as session:
        row = await session.scalar(
            select(ReceiptCandidateRow)
            .where(ReceiptCandidateRow.id == candidate_id)
            .with_for_update()
        )
        if row is None or not isinstance(row.resolution_result, dict):
            return
        if key in row.resolution_result:
            untagged = copy.deepcopy(row.resolution_result)
            untagged.pop(key)
            row.resolution_result = untagged
            row.updated_at = datetime.now(UTC)
            await session.commit()


async def _confirm(
    database: Database,
    storage: FilesystemObjectStorage,
    reviewer: UUID,
    candidate_id: UUID,
    name: str,
    value: str,
    rule: str,
    action: str = "CONFIRM",
) -> None:
    async with database.session() as session:
        uow = SqlUnitOfWork(session)
        candidate = await uow.processing.candidate(candidate_id)
        if candidate is None:
            return
        await ProcessingService(uow, storage).resolve_exception(
            candidate_id,
            reviewer,
            uuid4(),
            candidate.updated_at.isoformat(),
            name,
            action,
            value,
            AUTO_REASONS[rule],
        )


def _verified_fields(values: dict[str, str], machine: Any) -> list[str]:
    from relay.infrastructure.text_recheck import VERSION

    read = machine.get(VERSION) if isinstance(machine, dict) else None
    agreed = read.get("values") if isinstance(read, dict) else None
    agreed = agreed if isinstance(agreed, dict) else {}
    return ["amount", "currency"] + [
        name
        for name in ("reference_number", "date", "time")
        if name in values and agreed.get(name) == values[name]
    ]


def _text_amount(machine: Any) -> str | None:
    """The one amount the text reader saw (None when it saw none or several)."""
    from relay.infrastructure.text_recheck import (
        VERSION,
        amounts,
        hero_amount,
        transfer_from_fee,
        transfer_from_total,
    )

    read = machine.get(VERSION) if isinstance(machine, dict) else None
    if not isinstance(read, dict):
        return None
    printed = str(read.get("text") or "")
    hero = hero_amount(printed)
    if hero is not None:
        return hero
    found = amounts(printed)
    derived = transfer_from_fee(found) or transfer_from_total(printed)
    if derived is not None:
        return derived
    values = read.get("values")
    if isinstance(values, dict) and isinstance(values.get("amount"), str):
        alone: str | None = str(values["amount"])
    else:
        alone = next(iter(found)) if len(found) == 1 else None
    # A lone amount under 20 is the fee (at most 20 EGP) or a misread
    # ("425" as 4.25), never the transfer: leave the amount to the model.
    if alone is not None and float(alone) < FEE_CEILING:
        return None
    return alone


FEE_CEILING = 20.0


def _primary_wait() -> timedelta:
    """How long auto-confirm waits for classic PaddleOCR on a new receipt;
    set where the PaddleOCR reader runs (compose), 0 elsewhere."""
    try:
        return timedelta(minutes=float(os.environ.get("RELAY_PPOCR_WAIT_MINUTES", "0")))
    except ValueError:
        return timedelta(0)


async def _suggest_amount(
    database: Database, candidate_id: UUID, amount: str, reader: str = TEXT_READER
) -> dict[str, Any] | None:
    """Offer the text reader's amount (and EGP) as the suggestion."""
    async with database.session() as session:
        row = await session.scalar(
            select(ReceiptCandidateRow)
            .where(ReceiptCandidateRow.id == candidate_id)
            .with_for_update()
        )
        if row is None or not isinstance(row.resolution_result, dict):
            return None
        resolution = copy.deepcopy(row.resolution_result)
        applied, _ = apply_suggestions(
            resolution, {"amount": amount, "currency": "EGP"}, reader, "text"
        )
        if not applied:
            return None
        row.resolution_result = resolution
        row.updated_at = datetime.now(UTC)
        await session.commit()
        return resolution


def _lost_point(amount: Any) -> str | None:
    """4.25 -> "425.00": an amount under 20 EGP with cents is a separator the
    readers turned into a decimal point, not a transfer. Whole small amounts
    ("5.00") are left alone: they may be real."""
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, ValueError):
        return None
    if not 0 < value < Decimal(str(FEE_CEILING)) or value == value.to_integral_value():
        return None
    return f"{value * 100:.2f}"


def _payee(text: str) -> str | None:
    """Who a receipt says was paid, comparable between photos of it: the
    recipient's phone, else their (masked) name without spaces or stars."""
    from relay.infrastructure.text_recheck import parties

    found = parties(text.translate(_ARABIC_DIGITS))
    phone = found.get("recipient_phone")
    if phone:
        digits = re.sub(r"\D", "", phone)
        if digits:
            return "phone:" + digits
    name = re.sub(r"[\s*]", "", found.get("recipient_name") or "").casefold()
    return "name:" + name if name else None


_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _payer(machine: Any, tesseract: Any) -> str | None:
    """The sender's InstaPay address or account as Review shows it: classic
    PaddleOCR's reading first, else Tesseract's (not on a photo of a bank
    SMS, where the layout readers see other messages)."""
    from relay.infrastructure.ppocr_reader import latest
    from relay.infrastructure.text_recheck import VERSION as TEXT
    from relay.infrastructure.text_recheck import sender

    read = machine.get(TEXT) if isinstance(machine, dict) else None
    read = read if isinstance(read, dict) else {}
    paddle = latest(machine) if isinstance(machine, dict) else None
    if paddle is not None and not read.get("sms_photo"):
        found = sender(str(paddle.get("text") or ""))
        if found:
            return found
    return str(tesseract) if tesseract else None


def _paid_to_owner(texts: list[str], owner: tuple[str, str | None]) -> bool:
    """The account in Settings is read on the receipt: its phone, or its
    name or first name (YOUSSEF), unless another phone is printed."""
    from relay.infrastructure.text_recheck import recipient_check

    name, phone = owner
    names = {name.strip()}
    first = name.split()[0] if name.split() else ""
    if len(first) >= 3:
        names.add(first)
    return any(
        recipient_check(text.translate(_ARABIC_DIGITS), each, phone, True) == "match"
        for text in texts
        if text
        for each in names
        if each
    )


def _same_amount(first: Any, second: Any) -> bool:
    try:
        return float(first) == float(second)
    except (TypeError, ValueError):
        return False


OLD_RECEIPT_DAYS = 2  # a printed payment date this many days before arrival
# Paid late in the evening, the photo reaches the phone after midnight: the
# bank SMS of the evening before still counts, this long before the photo.
EVENING_BEFORE = timedelta(hours=12)


def _without_at(value: Any) -> Any:
    return (
        {key: item for key, item in value.items() if key != "at"}
        if isinstance(value, dict)
        else value
    )


def _local_day(moment: datetime, settings: Settings) -> str:
    zone = ZoneInfo(settings.receipt_timezone)
    return aware(moment).astimezone(zone).date().isoformat()


# How long a transfer shown "قيد التنفيذ" (pending) waits for its bank SMS
# before a person is told it never came. InstaPay returns a failed one's
# money within two working days.
PENDING_WAIT = timedelta(days=2)
# A bank SMS phone heard from within this long counts as connected (as the
# portal shows it).
BANK_PHONE_CONNECTED = timedelta(hours=1)


async def company_admin(session: Any) -> Any:
    """Who signs automatic decisions: the company's oldest active admin."""
    from relay.infrastructure.models import UserRow

    admins = select(UserRow.id).where(
        UserRow.is_active.is_(True),
        UserRow.deleted_at.is_(None),
        UserRow.role == "ADMIN",
    )
    company = current_tenant(session)
    if company is None:
        # Run outside a company: only a single-company install has an
        # obvious signer; with several, nobody signs and nothing is decided.
        companies = await active_tenants(session)
        if len(companies) != 1:
            return None
        company = companies[0]
    admins = admins.join(
        MembershipRow,
        (MembershipRow.user_id == UserRow.id) & (MembershipRow.tenant_id == company),
    )
    return await session.scalar(admins.order_by(UserRow.created_at).limit(1))


async def auto_confirm(
    database: Database,
    storage: FilesystemObjectStorage,
    settings: Settings,
    only: UUID | None = None,
) -> dict[str, int]:
    """Confirm a receipt when an incoming bank SMS backs it up:

    1. The receipt was sent to the owner (name, and phone on InstaPay
       receipts), when the admin has set who that is. When the recipient
       cannot be read (a photo of a screen) but nothing shows someone else,
       the SMS below still confirms it, provided no other receipt that day
       shows the same amount.
    2. A free incoming bank SMS with the same amount arrived on the same day
       (Cairo time) as the receipt image. Time of day does not matter; each
       SMS confirms one receipt only.
    3. When the same amount comes more than once that day, receipts from the
       same sender (or an unreadable one) need different references.
    4. Once one is confirmed, another receipt that day from the same sender
       to the same recipient (both read on both) with the same amount is
       rejected as its copy when no other bank SMS of that amount is free
       and the bank phones are connected; with a free one, it confirms it.

    Everything else stays in Review. Auto-confirmed receipts are tagged and
    never used for training.

    With ``only``, just that receipt is checked (a person pressed Re-check),
    still against every other receipt of its day."""
    from relay.application.errors import Conflict
    from relay.infrastructure.email_settings import recipient
    from relay.infrastructure.text_recheck import (
        VERSION,
        pending,
        recipient_check,
    )

    counts = {
        "sms_day": 0,
        "waiting": 0,
        "failed": 0,
        "copies": 0,
        "old": 0,
        "no_reference": 0,
        "pending": 0,
    }
    wait = _primary_wait()
    async with database.session() as session:
        reviewer = await company_admin(session)
        owner = await recipient(session)
        rows = (
            await session.execute(
                select(
                    ReceiptCandidateRow.id,
                    ReceiptCandidateRow.device_id,
                    ReceiptCandidateRow.resolution_result,
                    ReceiptCandidateRow.machine_result,
                    ReceiptCandidateRow.review_status,
                    RawEventRow.occurred_at,
                    ReceiptCandidateRow.created_at,
                )
                .join(RawEventRow, RawEventRow.id == ReceiptCandidateRow.raw_event_id)
                .where(
                    ReceiptCandidateRow.hidden_reason.is_(None),
                    ReceiptCandidateRow.review_status != ReviewStatus.REJECTED.value,
                )
                .order_by(RawEventRow.occurred_at, ReceiptCandidateRow.id)
            )
        ).all()
    if reviewer is None:
        return counts

    def facts(resolution: Any, machine: Any) -> dict[str, Any]:
        resolution = resolution if isinstance(resolution, dict) else {}
        fields = resolution.get("fields")
        values = {
            name: field.get("value")
            for name, field in (fields.items() if isinstance(fields, dict) else ())
            if isinstance(field, dict)
        }
        text = machine.get(VERSION) if isinstance(machine, dict) else None
        printed = text.get("text") if isinstance(text, dict) else None
        payee = _payee(printed) if isinstance(printed, str) else None
        if owner is not None:
            helper = _helper_read(machine) if isinstance(machine, dict) else None
            texts = [printed if isinstance(printed, str) else ""]
            if helper:
                texts += [str(helper.get("text") or ""), str(helper.get("latin") or "")]
            # One thing of the Settings account read is enough (the photo of
            # a screen often loses the rest).
            if _paid_to_owner(texts, owner):
                payee = "owner"
        tesseract_sender = text.get("sender") if isinstance(text, dict) else None
        return {
            "amount": values.get("amount"),
            "reference": values.get("reference_number"),
            "sender": tesseract_sender,
            "payer": _payer(machine, tesseract_sender),
            "recipient": payee,
        }

    status_of = {row[0]: row[4] for row in rows}
    device_of = {row[0]: row[1] for row in rows}
    arrived = {row[0]: row[6] for row in rows}

    # Every receipt of the day, confirmed or waiting, for the repeat check.
    known = [
        (candidate_id, _local_day(folder_at, settings), facts(resolution, machine))
        for candidate_id, _, resolution, machine, _, folder_at, _ in rows
    ]

    def repeats(
        candidate_id: UUID, day: str, mine: dict[str, Any]
    ) -> list[tuple[str, UUID]]:
        """Every other receipt that day with this amount that could be the
        same transfer: "reference" when both show the same reference (surely a
        copy), "sender" when both show the same sender, "amount" when either
        sender is unreadable (only the amount matches), and the references do
        not prove two transfers. Each with the other one."""
        found: list[tuple[str, UUID]] = []
        for other_id, other_day, other in known:
            if other_id == candidate_id or other_day != day:
                continue
            if other["amount"] != mine["amount"]:
                continue
            if (
                mine["reference"] is not None
                and mine["reference"] == other["reference"]
            ):
                found.append(("reference", other_id))
                continue
            same_sender = (
                mine["sender"] is None
                or other["sender"] is None
                or mine["sender"] == other["sender"]
            )
            different_refs = (
                mine["reference"] is not None
                and other["reference"] is not None
                and mine["reference"] != other["reference"]
            )
            if same_sender and not different_refs:
                read = mine["sender"] is not None and other["sender"] is not None
                found.append((("sender" if read else "amount"), other_id))
        return found

    def same_payment(
        candidate_id: UUID, day: str, mine: dict[str, Any], core: dict[str, Any]
    ) -> UUID | None:
        """A receipt confirmed that day with this amount, the same sender and
        the same recipient, both read on both receipts."""
        if not mine["payer"] or not mine["recipient"]:
            return None
        for other_id, other_day, other in known:
            if (
                other_id != candidate_id
                and other_day == day
                and status_of.get(other_id) == ReviewStatus.AUTO_ACCEPTED.value
                and _same_amount(other["amount"], core["amount"])
                and other["payer"] == mine["payer"]
                and other["recipient"] == mine["recipient"]
            ):
                found: UUID = other_id
                return found
        return None

    def repeated(
        candidate_id: UUID, day: str, mine: dict[str, Any]
    ) -> tuple[str, UUID] | None:
        """The receipt this one repeats, or None when it is the original.
        Same-reference copies are judged among themselves first; the original
        of a group is a confirmed one, else the best ranked (rank)."""
        matches = repeats(candidate_id, day, mine)
        group = [match for match in matches if match[0] == "reference"] or matches
        if not group:
            return None
        for match in group:
            if status_of.get(match[1]) == ReviewStatus.AUTO_ACCEPTED.value:
                return match
        best = min(group, key=lambda match: rank(match[1]))
        return best if rank(best[1]) < rank(candidate_id) else None

    first_seen = {
        candidate_id: aware(folder_at)
        for candidate_id, _, _, _, _, folder_at, _ in rows
    }

    def stale(
        candidate_id: UUID,
        folder_at: datetime,
        resolution: dict[str, Any],
        machine: Any,
    ) -> dict[str, Any] | None:
        """An old receipt shown again: its reference was on a receipt that
        reached a phone on an earlier day (same-day copies are hidden below),
        or its printed payment date is OLD_RECEIPT_DAYS or more before it
        reached the phone. Either can be a receipt reused to claim a payment
        twice, so a person checks it."""
        reference = facts(resolution, machine)["reference"]
        day = _local_day(folder_at, settings)
        if reference:
            for other_id, other_day, other in known:
                if (
                    other_id != candidate_id
                    and other["reference"] == reference
                    and other_day < day
                ):
                    return {
                        "kind": "reference",
                        "with": str(other_id),
                        "first_seen": first_seen[other_id].isoformat(),
                    }
        printed = (model_values(resolution, ("date",), ("text",)) or {}).get("date")
        try:
            paid = date.fromisoformat(printed) if printed else None
        except ValueError:
            paid = None
        if paid is None:
            return None
        if (date.fromisoformat(day) - paid).days >= OLD_RECEIPT_DAYS:
            return {"kind": "date", "paid_on": paid.isoformat()}
        return None

    facts_of = {candidate_id: mine for candidate_id, _, mine in known}

    def rank(candidate_id: UUID) -> tuple[bool, datetime, str]:
        """Which of two repeats is the original: one with a reference first
        (only it can be confirmed), then the one that arrived first."""
        moment = arrived.get(candidate_id)
        return (
            facts_of.get(candidate_id, {}).get("reference") is None,
            aware(moment) if moment is not None else datetime.max.replace(tzinfo=UTC),
            str(candidate_id),
        )

    def evening_before(
        candidate_id: UUID, folder_at: datetime, day: str, resolution: Any, amount: Any
    ) -> datetime | None:
        """From when an SMS of the day before backs this receipt: the photo
        came early in the day, or the receipt prints yesterday's date. Only
        when no receipt of yesterday shows the same amount."""
        zone = ZoneInfo(settings.receipt_timezone)
        today = date.fromisoformat(day)
        midnight = datetime(today.year, today.month, today.day, tzinfo=zone)
        yesterday = today - timedelta(days=1)
        since = aware(folder_at) - EVENING_BEFORE
        printed = (model_values(resolution, ("date",), ("text",)) or {}).get("date")
        try:
            paid = date.fromisoformat(printed) if printed else None
        except ValueError:
            paid = None
        if paid == yesterday:
            since = min(
                since,
                datetime(yesterday.year, yesterday.month, yesterday.day, tzinfo=zone),
            )
        if since >= midnight or not alone(candidate_id, yesterday.isoformat(), amount):
            return None
        return since

    def alone(candidate_id: UUID, day: str, amount: Any) -> bool:
        """No other receipt that day, waiting or confirmed, shows this amount."""
        return not any(
            other_id != candidate_id
            and other_day == day
            and other["amount"] is not None
            and _same_amount(other["amount"], amount)
            for other_id, other_day, other in known
        )

    async def bank_phones_connected(device_id: UUID, since: datetime) -> bool:
        """Every bank SMS phone this receipt's SMS can come from has been in
        touch since the receipt arrived, and within the last hour (shown as
        connected in the portal): a second payment's SMS would be here."""
        from relay.infrastructure.bank_accounts import sms_phones_for
        from relay.infrastructure.models import DeviceRow

        async with database.session() as session:
            sources = set(await sms_phones_for(session, device_id))
            if not sources:
                sources = set(
                    await session.scalars(
                        select(RawEventRow.device_id)
                        .where(RawEventRow.collector == "sms")
                        .distinct()
                    )
                )
            seen = list(
                await session.scalars(
                    select(DeviceRow.last_seen_at).where(DeviceRow.id.in_(sources))
                )
            )
        now = datetime.now(UTC)
        return (
            bool(sources)
            and len(seen) == len(sources)
            and all(
                moment is not None
                and aware(moment) >= since
                and now - aware(moment) < BANK_PHONE_CONNECTED
                for moment in seen
            )
        )

    async def same_photo(candidate_id: UUID, other_id: UUID, resolution: Any) -> bool:
        """This receipt's image is the other's photo saved again in another
        quality (see same_picture). Worked out once per pair, then noted."""
        from relay.infrastructure.same_picture import same_picture

        noted = resolution.get("same_photo") if isinstance(resolution, dict) else None
        if isinstance(noted, dict) and noted.get("with") == str(other_id):
            return bool(noted.get("same"))
        async with database.session() as session:
            found = await session.execute(
                select(ReceiptCandidateRow.id, BinaryObjectRow.storage_key)
                .join(
                    BinaryObjectRow, BinaryObjectRow.id == ReceiptCandidateRow.object_id
                )
                .where(ReceiptCandidateRow.id.in_((candidate_id, other_id)))
            )
            keys: dict[UUID, str] = {row[0]: row[1] for row in found}
        try:
            pictures = [
                storage.read(keys[candidate_id], MAX_IMAGE_BYTES),
                storage.read(keys[other_id], MAX_IMAGE_BYTES),
            ]
        except Exception:  # noqa: BLE001 - an image gone: a person compares
            return False
        same = await asyncio.to_thread(same_picture, *pictures)
        await _tag(
            database,
            candidate_id,
            "same_photo",
            {"with": str(other_id), "same": same},
            touch=False,
        )
        return same

    async def two_sources(confirmed_id: UUID, free_event_id: UUID) -> bool:
        """The message that confirmed ``confirmed_id`` and the free one are a
        bank SMS and an InstaPay app notification. Kept apart (further apart
        than the twin window that folds one transfer into one record), they
        can still be one transfer shown twice."""
        from relay.domain.events import INSTAPAY_SENDER
        from relay.infrastructure.sms_verification_models import SmsVerificationRow

        async with database.session() as session:
            first = await session.scalar(
                select(SmsVerificationRow.sms_event_id).where(
                    SmsVerificationRow.candidate_id == confirmed_id,
                    SmsVerificationRow.status == "VERIFIED",
                )
            )
            if first is None:
                return False
            found = await session.execute(
                select(RawEventRow.id, RawEventRow.payload).where(
                    RawEventRow.id.in_((first, free_event_id))
                )
            )
            senders = {
                row[0]: row[1].get("sender") if isinstance(row[1], dict) else None
                for row in found
            }
        if first not in senders or free_event_id not in senders:
            return False
        return (senders[first] == INSTAPAY_SENDER) != (
            senders[free_event_id] == INSTAPAY_SENDER
        )

    used: set[UUID] = set()

    async def waiting(candidate_id: UUID, resolution: Any, reason: str) -> None:
        """Leave it in Review, noting why (shown on the receipt): written only
        when the reason changes, without touching the receipt's version."""
        counts["waiting"] += 1
        noted = resolution.get("waiting_for") if isinstance(resolution, dict) else None
        if not isinstance(noted, dict) or noted.get("reason") != reason:
            await _tag(
                database, candidate_id, "waiting_for", {"reason": reason}, touch=False
            )

    for (
        candidate_id,
        device_id,
        resolution,
        machine,
        status,
        folder_at,
        created_at,
    ) in rows:
        if only is not None and candidate_id != only:
            continue
        if status != ReviewStatus.NEEDS_REVIEW.value:
            continue
        if not isinstance(resolution, dict):
            continue
        from relay.infrastructure.set_aside import KEPT

        if resolution.get(KEPT) is not None and only is None:
            # A person brought it back to Review: only a person decides it now
            # (no automatic confirmation, no automatic rejection as a copy).
            continue
        if "auto_confirmed" in resolution:
            # A confirmation that stopped half way (its bank SMS was linked
            # but saving the fields failed): go through it again. The SMS link
            # is replaced, not doubled.
            resolution = {
                key: value
                for key, value in resolution.items()
                if key != "auto_confirmed"
            }
        text = machine.get(VERSION) if isinstance(machine, dict) else None
        if not isinstance(text, dict) or text.get("payment_request"):
            await waiting(
                candidate_id, resolution, "text_reading"
            )  # wait for the text reading (or a request)
            continue
        helper = _helper_read(machine)
        if (
            helper is None
            and created_at is not None
            and (datetime.now(UTC) - aware(created_at) < wait)
        ):
            # Give classic PaddleOCR, the first reader, time to read it; after
            # that, Tesseract alone decides (PaddleOCR may be down).
            await waiting(candidate_id, resolution, "paddle_reading")
            continue
        old = stale(candidate_id, folder_at, resolution, machine)
        if old is not None:
            # Never confirmed by itself: it waits in Review with a red warning
            # (dashboard, email, and the Copies list on Transactions).
            if _without_at(resolution.get("old_receipt")) != old:
                await _tag(database, candidate_id, "old_receipt", old)
            counts["old"] += 1
            continue
        if resolution.get("old_receipt") is not None:
            await _untag(database, candidate_id, "old_receipt")
        unclear = False
        if owner is not None:
            name, phone = owner
            found = text.get("found")
            instapay = bool(found.get("brand")) if isinstance(found, dict) else False
            printed = str(text.get("text") or "")
            verdict = recipient_check(printed, name, phone, instapay)
            if helper is not None:
                # Classic PaddleOCR is the first reader: its verdict stands;
                # Tesseract's counts only when PaddleOCR could not read the
                # recipient.
                first = recipient_check(
                    str(helper["text"]),
                    name,
                    phone,
                    instapay or bool((helper.get("found") or {}).get("brand")),
                )
                if first != "unclear":
                    verdict = first
            tagged = resolution.get("recipient_mismatch")
            if verdict != "match":
                if not isinstance(tagged, dict) or tagged.get("kind") != verdict:
                    await _tag(
                        database, candidate_id, "recipient_mismatch", {"kind": verdict}
                    )
                if verdict == "different":
                    # Someone else's (another phone on an InstaPay screen): a
                    # person decides.
                    await waiting(candidate_id, resolution, "recipient")
                    continue
                # Not shown to be someone else (a bank-app receipt with some
                # other phone printed counts too): the exact bank SMS on the
                # shop's own account can still prove the money arrived
                # (checked below, more strictly: the amount alone that day).
                unclear = True
            elif tagged is not None:
                await _untag(database, candidate_id, "recipient_mismatch")
        tesseract_amount, helper_amount = _text_amount(machine), _helper_amount(helper)
        # Shown amount: classic PaddleOCR's when it read one (99% right on
        # confirmed receipts against Tesseract's 80%), else Tesseract's. When
        # they disagree, the bank SMS below decides between them.
        text_amount: str | None
        if helper_amount is not None:
            text_amount, amount_reader = helper_amount, HELPER_READER
        else:
            text_amount, amount_reader = tesseract_amount, TEXT_READER
        # An amount a person corrected (or confirmed) in Review stands: no
        # reader's amount replaces it, and only the bank SMS with exactly that
        # amount can confirm the rest.
        person_amount = reviewed_value(resolution, "amount")
        read_amount = model_values(resolution, ("amount",))
        if (
            person_amount is None
            and text_amount
            and (read_amount or {}).get("amount") != text_amount
        ):
            # The trained model sometimes drops a digit ("1,140" -> 114). The text
            # reader only offers an amount both of its readings agree on, so its
            # amount leads; the SMS check below then decides.
            fixed = await _suggest_amount(
                database, candidate_id, text_amount, amount_reader
            )
            if fixed is not None:
                resolution = fixed
        # A currency a person already confirmed counts like a read one (it
        # used to leave the receipt waiting for an amount forever).
        currency_read = reviewed_value(resolution, "currency") or (
            model_values(resolution, ("currency",)) or {}
        ).get("currency")
        # No currency read (the trained model often leaves it out): the shop
        # takes Egyptian pounds, so the bank SMS is still looked for.
        currency = currency_read or "EGP"
        currency_action = "CONFIRM" if currency_read else "CORRECT"
        amount_read = (model_values(resolution, ("amount",)) or {}).get("amount")
        amount = person_amount if person_amount is not None else amount_read
        core = {"amount": amount, "currency": currency} if amount and currency else None
        # No amount read, but a reader saw a total and its fee whose
        # difference has piasters (331 - 0.50 = 330.50, the big amount cut
        # off the photo): tried only against a bank SMS of exactly that
        # amount, never offered on its own (see transfer_with_piasters).
        piaster_reader: str | None = None
        if core is None and person_amount is None:
            from relay.infrastructure.text_recheck import VERSION as TEXT_VERSION

            texts = machine.get(TEXT_VERSION) if isinstance(machine, dict) else None
            for read, other_reader in ((texts, TEXT_READER), (helper, HELPER_READER)):
                derived = _piaster_amount(read)
                if derived is not None and alone(
                    candidate_id, _local_day(folder_at, settings), derived
                ):
                    core = {"amount": derived, "currency": currency}
                    piaster_reader = other_reader
                    break
        if core is None:
            await waiting(candidate_id, resolution, "no_amount")
            continue
        # "425" read as 4.25: try the amount without the lost separator. Only
        # the SMS check below can make it stick.
        read_as = core["amount"]
        scaled = (
            None
            if person_amount is not None or piaster_reader is not None
            else _lost_point(read_as)
        )
        if scaled is not None:
            core = core | {"amount": scaled}
        day = _local_day(folder_at, settings)
        # "قيد التنفيذ": sent, not settled yet. Its bank SMS may come hours
        # (up to two days) later, so any SMS in that span backs it.
        is_pending = pending(
            str(text.get("text") or "")
            + "\n"
            + (str(helper["text"]) if helper is not None else "")
        )
        pending_span = (
            (aware(folder_at) - timedelta(hours=1), aware(folder_at) + PENDING_WAIT)
            if is_pending
            else None
        )
        # The same sender paid the same person the same amount as a receipt
        # already confirmed that day, and that day's bank SMS of this amount
        # are all used: one payment, so this is a copy (both sender and
        # recipient must be read on both, so the comparison holds).
        mine = facts(resolution, machine)
        repeat = (
            None
            if isinstance(resolution.get("repeat_cleared"), dict)
            else repeated(candidate_id, day, mine)
        )
        if (
            repeat is not None
            and repeat[0] != "reference"
            and status_of.get(repeat[1]) == ReviewStatus.AUTO_ACCEPTED.value
            and device_of.get(repeat[1]) == device_id
            and await same_photo(candidate_id, repeat[1], resolution)
        ):
            # Same amount, and on the same phone the very photo of a confirmed
            # receipt saved again (compressed and full size, as WhatsApp does):
            # one payment, rejected below as its copy, whatever bank SMS is
            # still free.
            repeat = ("image", repeat[1])
        same = (
            None
            # A pending transfer's SMS can come up to two days later; a
            # same-reference (or same-photo) copy keeps its own rule below.
            if isinstance(resolution.get("repeat_cleared"), dict)
            or is_pending
            or (repeat is not None and repeat[0] in ("reference", "image"))
            else same_payment(candidate_id, day, mine, core)
        )
        if same is not None and not await bank_phones_connected(
            device_id, aware(folder_at)
        ):
            # The bank phone is offline (or not heard from since this receipt
            # came): the SMS of a second payment may still come, so nothing is
            # rejected until it is back; checked as before meanwhile.
            same = None
        if same is not None:
            async with database.session() as session:
                free = await build_sms_verification_service(
                    SqlUnitOfWork(session), settings
                ).match_by_day(
                    device_id,
                    candidate_id,
                    core["amount"],
                    core["currency"],
                    aware(folder_at),
                    frozenset(used),
                    evening_before(
                        candidate_id, folder_at, day, resolution, core["amount"]
                    ),
                )
            if free is None:
                from relay.infrastructure.copies import reject_copies

                tag = {"day": day, "kind": "same_payment", "with": str(same)}
                await _tag(database, candidate_id, "possible_repeat", tag)
                async with database.session() as session:
                    await reject_copies(
                        session, [candidate_id], reviewer, automatic=True
                    )
                counts["copies"] += 1
                continue
            # Another bank SMS of this amount is free: a second payment, so
            # it is not held as a repeat; that SMS confirms it below. Unless
            # the two messages are a bank SMS and an InstaPay notification,
            # one for each receipt: maybe one transfer shown twice, so it
            # waits in Review beside the confirmed one (marked "not a copy",
            # the free message confirms it). Two references read and
            # different prove two transfers: no repeat is found then.
            if repeat is not None and not await two_sources(same, free.event_id):
                repeat = None
        previous = resolution.get("possible_repeat")
        # The original goes on as usual (repeated() returns None for it); only
        # the copies wait in Review, shown side by side with it.
        if repeat is not None:
            kind, other_id = repeat
            confirmed = status_of.get(other_id) == ReviewStatus.AUTO_ACCEPTED.value
            tag = {"day": day, "kind": kind, "with": str(other_id)}
            if _without_at(previous) != tag:
                await _tag(database, candidate_id, "possible_repeat", tag)
            if kind in ("reference", "image") and confirmed:
                # Same reference (or the same photo) and amount as a confirmed
                # receipt: the same transfer sent again. Rejected as its copy,
                # no Review.
                from relay.infrastructure.copies import reject_copies

                async with database.session() as session:
                    await reject_copies(
                        session, [candidate_id], reviewer, automatic=True
                    )
                counts["copies"] += 1
                continue
            await waiting(candidate_id, resolution, "repeat")
            continue
        if previous is not None:
            await _untag(database, candidate_id, "possible_repeat")
        # No reference number read (a bank-app screen, a blurry photo): it
        # is confirmed like any receipt by a same-day bank SMS with the
        # amount, at any time of the day, and noted as having no reference.
        no_reference = model_values(resolution, ("reference_number",)) is None
        if (unclear or scaled) and not alone(candidate_id, day, core["amount"]):
            await waiting(
                candidate_id, resolution, "same_amount_twice"
            )  # two receipts could claim the one SMS
            continue
        # The shown amount first, then what the other reader saw (each only
        # if no other receipt that day shows it: one SMS, one receipt).
        tries: list[tuple[str, str | None, str | None]] = [
            (core["amount"], scaled, piaster_reader)
        ]
        for other, other_reader in (
            (tesseract_amount, TEXT_READER),
            (helper_amount, HELPER_READER),
        ):
            if (
                person_amount is None
                and other is not None
                and not any(_same_amount(other, tried) for tried, _, _ in tries)
                and alone(candidate_id, day, other)
            ):
                tries.append((other, None, other_reader))
        # A transfer with piasters, its big amount cut off: total - fee from
        # either reader's text, tried last and only against an exact SMS.
        from relay.infrastructure.text_recheck import VERSION as TEXT_VERSION

        texts = machine.get(TEXT_VERSION) if isinstance(machine, dict) else None
        for read, other_reader in (
            (texts, TEXT_READER),
            (helper, HELPER_READER),
        ):
            other = _piaster_amount(read)
            if (
                person_amount is None
                and other is not None
                and not any(_same_amount(other, tried) for tried, _, _ in tries)
                and alone(candidate_id, day, other)
            ):
                tries.append((other, None, other_reader))
        sms = None
        amount, lifted, reader = tries[0]
        for attempt in tries:
            amount, lifted, reader = attempt
            async with database.session() as session:
                sms = await build_sms_verification_service(
                    SqlUnitOfWork(session), settings
                ).match_by_day(
                    device_id,
                    candidate_id,
                    amount,
                    core["currency"],
                    aware(folder_at),
                    frozenset(used),
                    evening_before(candidate_id, folder_at, day, resolution, amount),
                    pending_span,
                )
            if sms is not None:
                break
        if sms is None:
            if piaster_reader is not None:
                # Total - fee had no exact bank SMS: still no amount read.
                await waiting(candidate_id, resolution, "no_amount")
                continue
            if no_reference:
                counts["no_reference"] += 1
            if is_pending:
                # Still settling: waits for its SMS; after two days a person
                # is told it never came (the bank returns failed ones by then).
                late = datetime.now(UTC) - aware(folder_at) >= PENDING_WAIT
                counts["pending"] += 1
                await waiting(
                    candidate_id,
                    resolution,
                    "pending_no_sms" if late else "pending_transfer",
                )
                continue
            if (
                RETRY_READ not in resolution
                and model_values(resolution, ("amount",)) is not None
            ):
                # The amount read has no bank SMS: read the photo again with
                # every engine in every form (turned, cropped and enlarged,
                # enhanced); only an amount exactly equal to a free bank SMS
                # of its day counts. Otherwise it stays in Review.
                await _mark_retry(
                    database,
                    settings,
                    candidate_id,
                    device_id,
                    aware(folder_at),
                    evening_before(
                        candidate_id, folder_at, day, resolution, core["amount"]
                    ),
                )
            await waiting(candidate_id, resolution, "no_sms")
            continue
        if lifted is not None:
            # The SMS proves the corrected amount: offer it before confirming.
            await _suggest_amount(database, candidate_id, lifted)
        elif reader is not None:
            # The SMS proves the other reader's amount.
            await _suggest_amount(database, candidate_id, amount, reader)
            core = core | {"amount": amount}
            read_as, scaled = amount, None
        values = dict(core)
        # The SMS makes the rest optional: keep what was read plausibly.
        if person_amount is None:
            for name in ("reference_number", "date", "time"):
                values |= model_values(resolution, (name,)) or {}
        # A date or time not read (or not settled by a person) is the bank
        # SMS's: the transfer time it states, else when it arrived.
        sms_time = sms.stated_local or sms.occurred_at.astimezone(
            ZoneInfo(settings.receipt_timezone)
        )
        from_sms = {
            name: value
            for name, value in (
                ("date", sms_time.strftime("%Y-%m-%d")),
                ("time", sms_time.strftime("%H:%M")),
            )
            # Only while it still blocks (not settled or left out by a
            # person), and not where a distant SMS asks the receipt's own.
            if name not in values
            and name in (resolution.get("blocking_fields") or ())
            and not resolution.get("sms_time_check")
        }
        try:
            used.add(sms.event_id)
            async with database.session() as session:
                await build_sms_verification_service(
                    SqlUnitOfWork(session), settings
                ).record_day_match(candidate_id, sms, reviewer)
            await _tag(
                database,
                candidate_id,
                "auto_confirmed",
                {
                    "rule": "sms_day",
                    "sms_event_id": str(sms.event_id),
                    # Fields fit to train on: the amount the bank SMS proves,
                    # plus readings both text passes agreed on independently.
                    "trained_fields": _verified_fields(values, machine),
                }
                | ({"recipient": "unclear"} if unclear else {})
                | ({"pending": True} if is_pending else {})
                | ({"no_reference": True} if no_reference else {})
                | (
                    {"retry": str(resolution[RETRY_READ].get("rule"))}
                    if isinstance(resolution.get(RETRY_READ), dict)
                    and resolution[RETRY_READ].get("state") == "read"
                    else {}
                )
                | ({"amount_read_as": read_as} if scaled else {}),
            )
            if unclear:
                await _untag(database, candidate_id, "recipient_mismatch")
            # The SMS's date and time first, while they still block.
            for name, value in from_sms.items():
                await _confirm(
                    database,
                    storage,
                    reviewer,
                    candidate_id,
                    name,
                    value,
                    "sms_day",
                    "CORRECT",
                )
            if person_amount is not None:
                # The person's amount is proven: with the SMS marker only the
                # amount and currency block, so re-saving the amount (and the
                # currency, if still open) finishes the receipt.
                await _tag(database, candidate_id, "sms_verified", {})
                await _confirm(
                    database,
                    storage,
                    reviewer,
                    candidate_id,
                    "amount",
                    person_amount,
                    "sms_day",
                    "CORRECT",
                )
                if reviewed_value(resolution, "currency") is None:
                    await _confirm(
                        database,
                        storage,
                        reviewer,
                        candidate_id,
                        "currency",
                        values["currency"],
                        "sms_day",
                        currency_action,
                    )
            # Optional-once-verified fields first: they stop being reviewable
            # once the SMS marker leaves only amount and currency blocking.
            for name in ["reference_number", "date", "time", "currency", "amount"]:
                if person_amount is not None or name not in values:
                    continue
                if name == "currency":
                    await _tag(database, candidate_id, "sms_verified", {})
                if reviewed_value(resolution, name) is not None:
                    continue  # a person settled it already
                await _confirm(
                    database,
                    storage,
                    reviewer,
                    candidate_id,
                    name,
                    values[name],
                    "sms_day",
                    currency_action if name == "currency" else "CONFIRM",
                )
            counts["sms_day"] += 1
            status_of[candidate_id] = ReviewStatus.AUTO_ACCEPTED.value
            if resolution.get("waiting_for") is not None:
                await _untag(database, candidate_id, "waiting_for")
        except Conflict as error:
            counts["failed"] += 1
            print(f"Left {candidate_id} for review: {error}")
    print(
        f"Auto-confirmed {counts['sms_day']} by a same-day bank SMS; "
        f"{counts['waiting']} wait for review; {counts['old']} old receipts "
        f"shown again; {counts['failed']} failed."
    )
    return counts


async def prefill_suggestions(
    uow: SqlUnitOfWork, document: dict[str, Any]
) -> dict[str, int]:
    """Attach suggested values (keyed by image SHA-256) to receipts under review.

    Suggestions are machine-only: every field still needs an operator to
    Confirm or Correct it, and fields an operator already decided are kept.
    """
    receipts = document.get("receipts")
    if not isinstance(receipts, dict):
        raise ValueError("Prefill file needs a receipts object.")
    source = str(document.get("source") or "prefill")[:64]
    rows = await uow.session.execute(
        select(ReceiptCandidateRow, BinaryObjectRow.content_hash)
        .join(BinaryObjectRow, BinaryObjectRow.id == ReceiptCandidateRow.object_id)
        .where(
            ReceiptCandidateRow.review_status == ReviewStatus.NEEDS_REVIEW.value,
            BinaryObjectRow.content_hash.in_(list(receipts)),
        )
        .with_for_update(of=ReceiptCandidateRow)
    )
    counts = {"receipts": 0, "fields": 0, "skipped": 0}
    now = datetime.now(UTC)
    for row, digest in rows:
        # Work on a copy: editing the loaded JSON in place would make the old
        # and new values compare equal, and SQLAlchemy would skip the UPDATE.
        resolution = copy.deepcopy(row.resolution_result)
        values = receipts.get(digest)
        if not isinstance(resolution, dict) or not isinstance(values, dict):
            continue
        fields, skipped = apply_suggestions(resolution, values, source, "prefill")
        counts["skipped"] += skipped
        counts["fields"] += fields
        changed = fields > 0
        if changed:
            row.resolution_result = resolution
            row.updated_at = now
            counts["receipts"] += 1
    await uow.commit()
    print(
        f"Prefilled {counts['fields']} fields on {counts['receipts']} receipts; "
        f"skipped {counts['skipped']} invalid values."
    )
    return counts


BULK_REASON = "bulk-confirmed from assistant readings"


async def confirm_suggestions(
    database: Database,
    storage: FilesystemObjectStorage,
    reviewer_id: UUID,
    document: dict[str, Any],
    public_url: str | None = None,
    spot_checks: int = 15,
) -> dict[str, int]:
    """Decide every remaining field from a reviewed readings file, as the
    given operator: Confirm/Correct a reading, Unavailable where none."""
    from relay.application.errors import Conflict
    from relay.application.processing import _exception_value

    receipts = document.get("receipts")
    if not isinstance(receipts, dict):
        raise ValueError("File needs a receipts object.")
    async with database.session() as session:
        rows = (
            await session.execute(
                select(ReceiptCandidateRow.id, BinaryObjectRow.content_hash)
                .join(
                    BinaryObjectRow, BinaryObjectRow.id == ReceiptCandidateRow.object_id
                )
                .where(
                    ReceiptCandidateRow.review_status
                    == ReviewStatus.NEEDS_REVIEW.value,
                    BinaryObjectRow.content_hash.in_(list(receipts)),
                )
            )
        ).all()
    counts = {"CONFIRM": 0, "CORRECT": 0, "UNAVAILABLE": 0, "receipts": 0, "failed": 0}
    finished: list[tuple[str, str]] = []
    for candidate_id, digest in rows:
        values = receipts.get(digest)
        if not isinstance(values, dict):
            continue
        try:
            for _ in range(len(PREFILL_FIELDS) + 2):
                async with database.session() as session:
                    service = ProcessingService(SqlUnitOfWork(session), storage)
                    candidate = await SqlUnitOfWork(session).processing.candidate(
                        candidate_id
                    )
                    if candidate is None:
                        break
                    resolution = candidate.resolution_result or {}
                    fields = resolution.get("fields")
                    blocking = resolution.get("blocking_fields")
                    if not isinstance(fields, dict) or not isinstance(blocking, list):
                        break
                    todo = [
                        name
                        for name in blocking
                        if isinstance(name, str)
                        and isinstance(field := fields.get(name), dict)
                        and field.get("reason") != "operator_unavailable"
                        and field.get("trust")
                        not in {"OPERATOR_CONFIRMED", "OPERATOR_CORRECTED"}
                    ]
                    if not todo:
                        break
                    name = todo[0]
                    field = fields[name]
                    if not isinstance(field, dict):
                        break
                    raw = values.get(name)
                    action, value = "UNAVAILABLE", None
                    if isinstance(raw, str) and raw:
                        adapter = resolution.get("adapter")
                        value = _exception_value(
                            name,
                            raw,
                            adapter=adapter if isinstance(adapter, str) else None,
                        )
                        listed = field.get("candidates")
                        offered = [field.get("value")] + [
                            item.get("normalized_value")
                            for item in (listed if isinstance(listed, list) else [])
                            if isinstance(item, dict)
                        ]
                        action = "CONFIRM" if value in offered else "CORRECT"
                    await service.resolve_exception(
                        candidate_id,
                        reviewer_id,
                        uuid4(),
                        candidate.updated_at.isoformat(),
                        name,
                        action,
                        value,
                        BULK_REASON,
                    )
                    counts[action] += 1
            counts["receipts"] += 1
            amount = values.get("amount") or "?"
            reference = values.get("reference_number") or "no reference"
            finished.append((str(candidate_id), f"{amount} EGP, {reference}"))
        except Conflict as error:
            counts["failed"] += 1
            print(f"Skipped {candidate_id}: {error}")
    print(
        f"Decided {counts['receipts']} receipts: {counts['CONFIRM']} confirmed, "
        f"{counts['CORRECT']} corrected, {counts['UNAVAILABLE']} unavailable; "
        f"{counts['failed']} skipped."
    )
    if finished:
        print(f"Spot-check these {min(spot_checks, len(finished))} in the portal:")
        base = (public_url or "").rstrip("/")
        for identifier, summary in random.sample(
            finished, min(spot_checks, len(finished))
        ):
            link = f"{base}/#/transactions/{identifier}" if base else identifier
            print(f"  {summary}  {link}")
    return counts


COMPANY_COMMANDS = {"process-pending-images", "verify-sms"}


async def _company_command(
    command: str, uow: SqlUnitOfWork, settings: Settings, limit: int | None
) -> None:
    if command == "process-pending-images":
        provider = create_tesseract_provider(
            settings.ocr_tesseract_executable,
            settings.ocr_tessdata_dir,
        )
        await ProcessingService(
            uow,
            FilesystemObjectStorage(settings.object_storage_root),
            PillowImagePreprocessor(),
            provider,
            InstaPayReceiptParser(),
            ocr_timeout_seconds=settings.ocr_timeout_seconds,
            stale_job_minutes=settings.processing_stale_minutes,
            evidence_extractor=InstaPayReceiptAdapter(provider),
        ).process_pending(limit=limit or settings.processing_batch_limit)
    elif command == "verify-sms":
        await build_sms_verification_service(uow, settings).run()


async def run(
    command: str,
    email: str | None,
    password: str | None,
    limit: int | None = None,
    *,
    out: Path | None = None,
    include_holdout: bool = False,
    device_id: UUID | None = None,
    images: list[tuple[str, bytes]] | None = None,
    prefill: dict[str, Any] | None = None,
) -> None:
    settings = load_settings()
    database = Database(settings)
    if command in COMPANY_COMMANDS:
        # Scheduled work: once per company, on that company's data only.
        async def once() -> None:
            async with database.session() as session:
                await _company_command(command, SqlUnitOfWork(session), settings, limit)

        try:
            await for_each_company(database, once)
        finally:
            await database.close()
        return
    try:
        async with database.session() as session:
            uow = SqlUnitOfWork(session)
            passwords = Argon2Passwords()
            if command == "create-admin" and password is not None:
                made = await create_admin(uow, passwords, str(email), password)
                from relay.infrastructure.models import UserRow
                from relay.infrastructure.platform import owners_email

                if owners_email(made.email):
                    # Made on the server by the operator: the platform owner.
                    await session.execute(
                        update(UserRow)
                        .where(UserRow.id == made.id)
                        .values(platform_admin=True)
                    )
                    await session.commit()
            elif command == "reset-password" and email:
                found = await uow.users.get_by_email(email)
                if found is None or not found.is_active:
                    raise ValueError("No active account with that email.")
                if password is not None:
                    await uow.users.set_password(
                        found.id, await passwords.hash(password)
                    )
                    await uow.recovery.close_reset_tokens(found.id, datetime.now(UTC))
                    await uow.commit()
            elif command == "list-admins":
                for admin in await uow.users.list_active():
                    print(admin.email)
            elif command == "disable-user" and email is not None:
                await disable_user(uow, email)
            elif command == "purge-expired-events":
                await OperationsService(
                    uow,
                    audit_retention_days=settings.operator_audit_retention_days,
                ).purge_expired_audit()
                await ProcessingService(
                    uow,
                    FilesystemObjectStorage(settings.object_storage_root),
                ).purge_expired()
                await BinaryService(
                    uow,
                    FilesystemObjectStorage(settings.object_storage_root),
                    retention_days=settings.image_object_retention_days,
                    transaction_retention_days=settings.transaction_retention_days,
                    session_hours=settings.image_upload_session_hours,
                    max_active_uploads=settings.image_max_active_uploads,
                    uploads_per_hour=settings.image_uploads_per_hour,
                    stored_bytes_per_device=settings.image_stored_bytes_per_device,
                ).purge_expired()
                await EventService(
                    uow, retention_days=settings.raw_event_retention_days
                ).purge_expired()
            elif command == "reopen-rejected":
                await reopen_rejected(uow, device_id)
            elif command == "model-suggest":
                from relay.infrastructure.donut_reader import DonutReader

                model_dir = Path(os.environ.get("RELAY_MODEL_DIR", "/model"))
                if not (model_dir / "reader-config.json").exists():
                    print("No trained model found; nothing to do.")
                else:
                    await model_suggest(
                        database,
                        FilesystemObjectStorage(settings.object_storage_root),
                        DonutReader(
                            model_dir,
                            Path(
                                os.environ.get(
                                    "RELAY_BASE_MODEL_DIR", "/opt/donut-base"
                                )
                            ),
                        ),
                        limit or 20,
                    )
                    # Each company's receipts, signed by its own admin.
                    await for_each_company(
                        database,
                        lambda: auto_confirm(
                            database,
                            FilesystemObjectStorage(settings.object_storage_root),
                            settings,
                        ),
                    )
            elif command == "prefill-suggestions" and prefill is not None:
                await prefill_suggestions(uow, prefill)
            elif command == "confirm-suggestions" and prefill is not None and email:
                reviewer = await uow.users.get_by_email(email)
                if reviewer is None or not reviewer.is_active:
                    raise ValueError("No active account with that email.")
                await confirm_suggestions(
                    database,
                    FilesystemObjectStorage(settings.object_storage_root),
                    reviewer.id,
                    prefill,
                    settings.operator_public_url,
                )
            elif command == "import-images" and device_id is not None:
                await import_images(uow, settings, device_id, images or [])
            elif command in {"capture-training", "export-training"}:
                training = TrainingDatasetService(
                    uow,
                    FilesystemObjectStorage(settings.object_storage_root),
                    FilesystemDatasetStore(settings.training_dataset_root),
                )
                if command == "capture-training":
                    await training.capture(limit=limit or 100)
                elif out is not None:
                    await training.export(out, include_holdout=include_holdout)
    finally:
        await database.close()


async def run_steps(steps: list[tuple[str, Callable[[], Awaitable[Any]]]]) -> list[str]:
    """Run each step of a pass on its own: one that fails is logged by name
    and the rest still run (auto-confirm and the shift close never starve
    behind a failing step). Returns the names that failed."""
    failed: list[str] = []
    for name, action in steps:
        try:
            await action()
        except Exception as error:  # keep the pass going; no details logged
            failed.append(name)
            print(f"Reader step {name} failed ({type(error).__name__}).", flush=True)
    return failed


# Steps that go over the companies themselves.
ACROSS_COMPANIES = {"auto_close_shift", "daily_summaries", "stop_unpaid"}


async def daily_summaries(database: Database, settings: Settings) -> int:
    """Each company's daily summary email, at the time its admin chose."""
    from relay.infrastructure.report_schedule import send_daily_summaries

    return await send_daily_summaries(database, settings)


async def stop_unpaid_companies(database: Database, settings: Settings) -> None:
    """Suspend companies whose subscription ended over a week ago."""
    from zoneinfo import ZoneInfo

    from relay.infrastructure.billing import stop_unpaid

    today = datetime.now(ZoneInfo(settings.receipt_timezone)).date()
    async with database.session() as session:
        stopped = await stop_unpaid(session, today)
    for company in stopped:
        print(f"billing.company_stopped tenant_id={company}", flush=True)


def per_company(
    database: Database, steps: list[tuple[str, Callable[[], Awaitable[Any]]]]
) -> list[tuple[str, Callable[[], Awaitable[Any]]]]:
    """Each step run once per company, working only on that company's data.
    The shift close already goes company by company, branch by branch."""

    def each(action: Callable[[], Awaitable[Any]]) -> Callable[[], Awaitable[Any]]:
        return lambda: for_each_company(database, action)

    return [
        (name, action if name in ACROSS_COMPANIES else each(action))
        for name, action in steps
    ]


async def reader_loop(settings: Settings, interval_seconds: int = 60) -> None:
    """Keep the receipt model loaded and, every minute, read new receipts,
    match bank SMS and auto-confirm. One pass at a time."""
    from relay.infrastructure.copies import unhide_copies

    storage = FilesystemObjectStorage(settings.object_storage_root)
    model_dir = Path(os.environ.get("RELAY_MODEL_DIR", "/model"))
    reader: Any = None
    if (model_dir / "reader-config.json").exists():
        from relay.infrastructure.donut_reader import DonutReader

        reader = DonutReader(
            model_dir, Path(os.environ.get("RELAY_BASE_MODEL_DIR", "/opt/donut-base"))
        )
    provider = create_tesseract_provider(
        settings.ocr_tesseract_executable, settings.ocr_tessdata_dir
    )
    database = Database(settings)
    try:

        async def process() -> None:
            async with database.session() as session:
                await ProcessingService(
                    SqlUnitOfWork(session),
                    storage,
                    PillowImagePreprocessor(),
                    provider,
                    InstaPayReceiptParser(),
                    ocr_timeout_seconds=settings.ocr_timeout_seconds,
                    stale_job_minutes=settings.processing_stale_minutes,
                    evidence_extractor=InstaPayReceiptAdapter(provider),
                ).process_pending(limit=settings.processing_batch_limit)

        async def suggest() -> None:
            await model_suggest(database, storage, reader, 20)

        async def verify_sms() -> None:
            async with database.session() as session:
                await build_sms_verification_service(
                    SqlUnitOfWork(session), settings
                ).run()

        while True:
            started = time.monotonic()
            steps: list[tuple[str, Callable[[], Awaitable[Any]]]] = [
                ("process", process),
                ("unhide_receipt_like", lambda: unhide_receipt_like(database)),
                (
                    "text_pass",
                    lambda: text_pass(
                        database, storage, provider, tuple(settings.ocr_languages), 4
                    ),
                ),
                ("sms_photo_backfill", lambda: sms_photo_backfill(database)),
                ("helper_reopen", lambda: helper_reopen(database)),
                ("review_unreadable", lambda: review_unreadable(database)),
                ("clip_pass", lambda: clip_pass(database, storage, 10)),
                ("hide_non_receipts", lambda: hide_non_receipts(database)),
                ("rescue_hidden", lambda: rescue_hidden(database, settings)),
                ("reopen_rescued", lambda: reopen_rescued(database)),
                ("auto_close_shift", lambda: auto_close_shift(database, settings)),
                ("daily_summaries", lambda: daily_summaries(database, settings)),
                ("stop_unpaid", lambda: stop_unpaid_companies(database, settings)),
                ("rehide_failed", lambda: rehide_failed(database)),
                ("unhide_copies", lambda: unhide_copies(database)),
                ("helper_suggest", lambda: helper_suggest(database)),
                ("sms_verification", verify_sms),
            ]
            if reader is not None:
                steps.append(("model_suggest", suggest))
            steps.append(
                ("auto_confirm", lambda: auto_confirm(database, storage, settings))
            )
            # After auto-confirm: a late confirmation changes a closed shift.
            steps.append(
                ("shift_corrections", lambda: shift_corrections(settings, database))
            )
            await run_steps(per_company(database, steps))
            elapsed = time.monotonic() - started
            await asyncio.sleep(max(5.0, interval_seconds - elapsed))
    finally:
        await database.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Relay operator maintenance")
    parser.add_argument(
        "command",
        choices=[
            "create-admin",
            "disable-user",
            "purge-expired-events",
            "process-pending-images",
            "capture-training",
            "export-training",
            "verify-sms",
            "import-images",
            "reopen-rejected",
            "prefill-suggestions",
            "confirm-suggestions",
            "model-suggest",
            "reset-password",
            "list-admins",
            "daily-report",
            "reader-loop",
            "eval-reader",
            "reconcile",
            "vl-loop",
            "ppocr-loop",
            "check-alerts",
            "retry-hidden",
            "pair-instapay",
        ],
    )
    parser.add_argument("--email")
    parser.add_argument("--limit", type=int, choices=range(1, 101))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--include-holdout", action="store_true")
    parser.add_argument("--device", type=UUID)
    parser.add_argument("--dir", type=Path)
    parser.add_argument("--file", type=Path)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--day", type=date.fromisoformat)
    args = parser.parse_args()
    if args.command == "check-alerts":
        from relay.infrastructure.alerts import check_alerts

        try:
            sent = asyncio.run(check_alerts(load_settings()))
            print(f"Emailed {sent} new warning(s).")
            return 0
        except Exception as error:
            print(f"Operation failed ({type(error).__name__}).", file=sys.stderr)
            return 1
    if args.command == "pair-instapay":
        # One-off: fold --day's InstaPay notifications into their bank SMS.
        if args.day is None:
            print("Give --day YYYY-MM-DD.", file=sys.stderr)
            return 2
        settings = load_settings()

        async def pair() -> int:
            database = Database(settings)
            try:
                return await pair_instapay(database, settings, args.day)
            finally:
                await database.close()

        print(f"Paired {asyncio.run(pair())} InstaPay notification(s) of {args.day}.")
        return 0
    if args.command == "retry-hidden":
        # One-off: photos of --day hidden as not a receipt while a bank SMS
        # of that day is unclaimed are queued to be read again.
        if args.day is None:
            print("Give --day YYYY-MM-DD.", file=sys.stderr)
            return 2
        settings = load_settings()

        async def queue() -> int:
            database = Database(settings)
            try:
                counts = await for_each_company(
                    database, lambda: rescue_hidden(database, settings, args.day)
                )
                return sum(counts)
            finally:
                await database.close()

        queued = asyncio.run(queue())
        print(f"Queued {queued} photo(s) of {args.day} to be read again.")
        return 0
    if args.command == "ppocr-loop":
        from relay.infrastructure.ppocr_reader import ppocr_loop

        settings = load_settings()

        async def text_lines() -> None:
            database = Database(settings)
            try:
                await ppocr_loop(
                    database, FilesystemObjectStorage(settings.object_storage_root)
                )
            finally:
                await database.close()

        asyncio.run(text_lines())
        return 0
    if args.command == "vl-loop":
        from relay.infrastructure.vl_reader import vl_loop

        settings = load_settings()

        async def model_reader() -> None:
            database = Database(settings)
            try:
                await vl_loop(
                    database,
                    FilesystemObjectStorage(settings.object_storage_root),
                    os.environ.get("RELAY_VL_URL", "http://ocr:8080"),
                )
            finally:
                await database.close()

        asyncio.run(model_reader())
        return 0
    if args.command == "reconcile":
        from relay.infrastructure.reconcile import reconcile

        settings = load_settings()
        zone = ZoneInfo(settings.receipt_timezone)
        day = args.day or (datetime.now(zone) - timedelta(days=1)).date()
        try:
            print("\n".join(asyncio.run(reconcile(settings, day))))
            return 0
        except Exception as error:
            print(f"Operation failed ({type(error).__name__}).", file=sys.stderr)
            return 1
    if args.command == "eval-reader":
        from relay.infrastructure.reader_eval import evaluate_reader

        try:
            return evaluate_reader(load_settings(), args.file, args.force)
        except Exception as error:
            print(f"Operation failed ({type(error).__name__}).", file=sys.stderr)
            return 1
    if args.command in {"daily-report", "reader-loop"}:
        try:
            if args.command == "reader-loop":
                asyncio.run(reader_loop(load_settings()))
            else:
                asyncio.run(send_daily_report(load_settings(), force=args.force))
            return 0
        except Exception as error:
            print(f"Operation failed ({type(error).__name__}).", file=sys.stderr)
            return 1
    try:
        email = None
        if args.command in {
            "create-admin",
            "disable-user",
            "reset-password",
            "confirm-suggestions",
        }:
            if args.email is None:
                raise ValueError("Email is required.")
            email = str(TypeAdapter(EmailStr).validate_python(args.email)).lower()
            if len(email) > 254:
                raise ValueError("Email is too long.")
        elif args.email is not None:
            raise ValueError("Email is not accepted for this command.")
        limited = {"process-pending-images", "capture-training", "model-suggest"}
        if args.command not in limited and args.limit is not None:
            raise ValueError("Limit is accepted only for bounded batch commands.")
        if args.command == "export-training":
            if args.out is None:
                raise ValueError("Export requires --out.")
        elif args.out is not None or args.include_holdout:
            raise ValueError("Export options are accepted only for export-training.")
        if args.command == "import-images":
            if args.device is None or args.dir is None:
                raise ValueError("Import requires --device and --dir.")
        elif args.dir is not None or (
            args.device is not None and args.command != "reopen-rejected"
        ):
            raise ValueError("Device and folder are accepted only for import-images.")
        file_commands = {"prefill-suggestions", "confirm-suggestions"}
        if args.file is not None and args.command not in file_commands:
            raise ValueError("--file is accepted only for suggestion commands.")
        password = None
        if args.command in {"create-admin", "reset-password"}:
            if not sys.stdin.isatty():
                raise ValueError("Use an interactive terminal for password entry.")
            password = getpass.getpass("Password (12-1024 characters): ")
            confirmation = getpass.getpass("Confirm password: ")
            if password != confirmation:
                raise ValueError("Passwords do not match.")
            if not 12 <= len(password) <= 1024:
                raise ValueError("Password must contain 12 to 1024 characters.")
        if args.command in limited:
            asyncio.run(run(args.command, email, password, args.limit))
        elif args.command == "import-images":
            if not isinstance(args.dir, Path):
                raise ValueError("Import requires --dir.")
            images = read_images(args.dir)
            asyncio.run(
                run(args.command, None, None, device_id=args.device, images=images)
            )
        elif args.command == "export-training":
            asyncio.run(
                run(
                    args.command,
                    None,
                    None,
                    out=args.out,
                    include_holdout=args.include_holdout,
                )
            )
        elif args.command == "reopen-rejected":
            asyncio.run(run(args.command, None, None, device_id=args.device))
        elif args.command in file_commands:
            if not isinstance(args.file, Path):
                raise ValueError("Prefill requires --file.")
            document = json.loads(args.file.read_text(encoding="utf-8"))
            if not isinstance(document, dict):
                raise ValueError("Prefill file must be a JSON object.")
            asyncio.run(run(args.command, email, None, prefill=document))
        else:
            asyncio.run(run(args.command, email, password))
    except (ValidationError, ValueError, ApplicationError, RuntimeError):
        print(
            "Operation failed. Check input, configuration, and account state.",
            file=sys.stderr,
        )
        return 1
    except Exception as error:
        # Driver exceptions can contain database passwords or SQL parameters,
        # so only the error type is shown.
        print(
            "Operation failed. Check database availability and migrations. "
            f"({type(error).__name__})",
            file=sys.stderr,
        )
        return 1
    print("Operation completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
