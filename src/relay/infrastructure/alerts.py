"""Warnings that need someone now, so a silent phone is noticed the same
evening and not the next day:

- a receipt phone has not contacted Relay for over an hour in working hours
  (app closed by battery saving, phone off or offline), or the bank SMS phone
  for over 30 minutes (two missed check-ins, as the Bank SMS page shows);
- an incoming bank SMS is over an hour old and no receipt matches it (the
  photo never reached Relay, or it is waiting in Review);
- an old receipt shown again: its reference was already on a receipt from an
  earlier day, or its printed date is days before it reached the phone;
- the bank SMS phone talks to Relay but holds bank SMS it has not sent for
  over 10 minutes (as its own report says);
- the bank SMS phone sends bank SMS but no InstaPay notification at all
  today (its notification access is off), so payments without a bank SMS
  cannot be confirmed.

Shown on the dashboard and emailed, each warning once, by ``check-alerts``.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from relay.domain.delivery import explain
from relay.domain.devices import DeviceStatus
from relay.domain.phone_fixes import confirmed_fixes
from relay.infrastructure.agent_repository import SqlAgentRepository
from relay.infrastructure.config import Settings
from relay.infrastructure.connection_log import (
    PHONE_THRESHOLD,
    REPORT_WINDOW,
    SMS_THRESHOLD,
    _sms_enabled,
    connection_gaps,
    working_part,
)
from relay.infrastructure.event_models import RawEventRow
from relay.infrastructure.models import DeviceRow
from relay.infrastructure.phone_health import describe as health_words
from relay.infrastructure.phone_health import summary
from relay.infrastructure.processing_models import ReceiptCandidateRow
from relay.infrastructure.sms_verification_models import SmsVerificationRow

WORK_STARTS, WORK_ENDS = 9, 23  # receipt hours, local time
QUIET = timedelta(hours=1)  # how long before something counts as missing
SMS_PHONE_QUIET = timedelta(minutes=30)  # bank SMS phone: two missed check-ins
# A bank SMS still on the phone this long (its report says so): not sending.
SMS_STUCK = timedelta(minutes=10)
INSTAPAY_QUIET = timedelta(hours=3)  # bank SMS this old, still no notification
INSTAPAY_STOPPED = 3  # bank SMS in a row, none with InstaPay, after some did
# A bank SMS that says it is an InstaPay transfer, still without InstaPay's own
# notification this long after: the second source is not working.
INSTAPAY_MISSING = timedelta(minutes=10)
# A receipt from a phone with a bank SMS phone, still without its SMS.
RECEIPT_WITHOUT_SMS = timedelta(minutes=15)
SENT_KEY = "alerts_sent"
# Stages a phone setting can slow down: the app catching the SMS and sending it.
PHONE_SIDE = {"to_app", "to_send"}
STAGE_WORDS = {
    "to_phone": "before it reached the phone (network or phone off)",
    "to_app": "on the phone, before the app caught it",
    "to_send": "on the phone, waiting to be sent",
    "to_server": "on its way to the server",
}


async def current_alerts(
    session: AsyncSession, settings: Settings, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Open warnings, oldest first. Each has a stable ``key`` (for emailing
    once), a ``kind``, and what the portal shows."""
    from relay.domain.sms_verification import SmsDirection, parse_sms_payload

    moment = now or datetime.now(UTC)
    zone = ZoneInfo(settings.receipt_timezone)
    local = moment.astimezone(zone)
    alerts: list[dict[str, Any]] = []

    if WORK_STARTS <= local.hour < WORK_ENDS:
        phones = await session.execute(
            select(
                DeviceRow.id,
                DeviceRow.name,
                DeviceRow.last_seen_at,
                DeviceRow.health,
                DeviceRow.app_version,
            ).where(
                DeviceRow.status == DeviceStatus.ACTIVE,
                select(RawEventRow.id)
                .where(
                    RawEventRow.device_id == DeviceRow.id,
                    RawEventRow.collector == "images",
                )
                .exists(),
            )
        )
        listed = phones.all()
        # A cashier phone behind the newest version another cashier phone
        # runs probably missed the update prompt: install it by hand.
        newest = max((_version(row[4]) for row in listed), default=())
        for device_id, name, _, _, version in listed:
            if version and newest and _version(version) < newest:
                alerts.append(
                    {
                        "key": f"old_app:{device_id}:{version}",
                        "kind": "old_app",
                        "device": str(name),
                        "version": str(version),
                        "latest": ".".join(str(part) for part in newest),
                        "since": None,
                    }
                )
        for device_id, name, seen, health, _ in listed:
            if seen is not None and moment - _aware(seen) < QUIET:
                continue
            alerts.append(
                {
                    "key": f"silent:{device_id}:{local.date().isoformat()}",
                    "kind": "silent_phone",
                    "device": str(name),
                    "since": _aware(seen).isoformat() if seen else None,
                    "health": summary(health),
                }
            )
        # The bank SMS phone (sends SMS, never photos): a silent one means bank
        # SMS and InstaPay notifications stop reaching Relay.
        bank_phones = await session.execute(
            select(
                DeviceRow.id, DeviceRow.name, DeviceRow.last_seen_at, DeviceRow.health
            ).where(
                DeviceRow.status == DeviceStatus.ACTIVE,
                DeviceRow.deleted_at.is_(None),
                select(RawEventRow.id)
                .where(
                    RawEventRow.device_id == DeviceRow.id,
                    RawEventRow.collector == "sms",
                )
                .exists(),
                ~select(RawEventRow.id)
                .where(
                    RawEventRow.device_id == DeviceRow.id,
                    RawEventRow.collector == "images",
                )
                .exists(),
            )
        )
        for device_id, name, seen, health in bank_phones.all():
            if seen is not None and moment - _aware(seen) < SMS_PHONE_QUIET:
                waiting = _sms_waiting(health, moment)
                if waiting is not None:
                    alerts.append(
                        {
                            "key": f"sms_waiting:{device_id}:{local.date()}",
                            "kind": "silent_phone",
                            "device": str(name),
                            "bank": True,
                            "waiting": waiting[0],
                            "since": waiting[1].isoformat(),
                            "health": summary(health),
                        }
                    )
                continue
            alerts.append(
                {
                    "key": f"silent:{device_id}:{local.date().isoformat()}",
                    "kind": "silent_phone",
                    "device": str(name),
                    "bank": True,
                    "since": _aware(seen).isoformat() if seen else None,
                    "health": summary(health),
                }
            )

    # Every disconnection that ended today, for the part inside working hours.
    # Only an ended one: a silence still going on is the silent_phone warning.
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    agents = SqlAgentRepository(session)
    gap_phones = await session.execute(
        select(DeviceRow.id, DeviceRow.name).where(
            DeviceRow.status == DeviceStatus.ACTIVE,
            DeviceRow.deleted_at.is_(None),
            select(RawEventRow.id)
            .where(
                RawEventRow.device_id == DeviceRow.id,
                RawEventRow.collector.in_(("images", "sms")),
            )
            .exists(),
        )
    )
    for device_id, name in gap_phones.all():
        sms_phone = _sms_enabled((await agents.configuration(device_id)).settings)
        contacts = await agents.contacts_between(
            device_id, midnight - timedelta(days=1), moment + REPORT_WINDOW
        )
        if not contacts:
            continue  # no data: we cannot tell it was disconnected
        threshold = SMS_THRESHOLD if sms_phone else PHONE_THRESHOLD
        for gap in connection_gaps(
            contacts,
            midnight,
            midnight + timedelta(days=1),
            threshold,
            sms_phone,
            moment,
        ):
            if gap.open or not _gap_listed(gap.end, moment, zone):
                continue
            part = working_part(gap, zone, WORK_STARTS, WORK_ENDS, threshold)
            if part is None:
                continue
            alerts.append(
                {
                    "key": f"phone_gap:{device_id}:{gap.start.isoformat()}",
                    "kind": "phone_gap",
                    "device": str(name),
                    "since": part[0].isoformat(),
                    "until": part[1].isoformat(),
                    "cause": gap.cause,
                    "detail": gap.detail,
                    "fixes": [
                        {"cause": fix.cause, "en": fix.en, "ar": fix.ar}
                        for fix in gap.fixes
                    ],
                }
            )

    # Today only (local time): the list starts empty every morning; older
    # unmatched SMS are in the daily report.
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    matched = select(SmsVerificationRow.sms_event_id).where(
        SmsVerificationRow.sms_event_id.is_not(None)
    )
    texts = await session.execute(
        select(RawEventRow.id, RawEventRow.occurred_at, RawEventRow.payload)
        .where(
            RawEventRow.collector == "sms",
            RawEventRow.occurred_at >= midnight,
            RawEventRow.occurred_at < moment - QUIET,
            RawEventRow.id.not_in(matched),
        )
        .order_by(RawEventRow.occurred_at)
    )
    for event_id, occurred, payload in texts.all():
        parsed = parse_sms_payload(payload)
        if parsed is None or parsed.direction != SmsDirection.IN:
            continue
        alerts.append(
            {
                "key": f"sms:{event_id}",
                "kind": "sms_without_receipt",
                "amount": f"{parsed.amount:.2f}",
                "currency": parsed.currency,
                "since": _aware(occurred).isoformat(),
            }
        )

    # A bank SMS phone whose app says it may no longer read InstaPay's
    # notifications (Relay Bank SMS 0.9.4+): at any hour, until it is fixed.
    for device_id, name, health in await session.execute(
        select(DeviceRow.id, DeviceRow.name, DeviceRow.health).where(
            DeviceRow.status == DeviceStatus.ACTIVE, DeviceRow.deleted_at.is_(None)
        )
    ):
        if not isinstance(health, dict):
            continue
        # Access off, or (0.9.9+) access on but the reader not connected.
        off = health.get("instapay_allowed") is False
        if off or health.get("instapay_connected") is False:
            alerts.append(
                {
                    "key": f"instapay_off:{device_id}:{local.date().isoformat()}",
                    "kind": "no_instapay",
                    "device": str(name),
                    "access_off": off,
                    "disconnected": not off,
                    "since": None,
                }
            )

    if WORK_STARTS <= local.hour < WORK_ENDS:
        alert = await _no_instapay(session, midnight, moment)
        if alert is not None:
            alerts.append(alert)

    old = await session.execute(
        select(
            ReceiptCandidateRow.id,
            ReceiptCandidateRow.created_at,
            ReceiptCandidateRow.resolution_result,
            DeviceRow.name,
        )
        .join(DeviceRow, DeviceRow.id == ReceiptCandidateRow.device_id)
        .where(
            ReceiptCandidateRow.review_status == "NEEDS_REVIEW",
            ReceiptCandidateRow.hidden_reason.is_(None),
            ReceiptCandidateRow.created_at >= midnight.astimezone(UTC),
            ReceiptCandidateRow.resolution_result["old_receipt"]
            .as_string()
            .is_not(None),
        )
        .order_by(ReceiptCandidateRow.created_at)
    )
    for candidate_id, created, resolution, device in old.all():
        alerts.append(_old_receipt(candidate_id, created, resolution, device))

    for item in await _receipts_without_sms(session, midnight, moment):
        alerts.append(item)

    from relay.infrastructure.set_aside import rejected_with_sms

    for item in await rejected_with_sms(session, local.date(), zone):
        alerts.append(
            {
                "key": f"rejected:{item['id']}",
                "kind": "rejected_with_sms",
                "id": item["id"],
                "amount": item["sms"]["amount"],
                "currency": item["sms"]["currency"],
                "since": item["sms"]["at"],
                "arrived": item["arrived"],
            }
        )

    alerts.extend(await _late_sms(session, midnight, moment))
    return alerts


async def _late_sms(
    session: AsyncSession, midnight: datetime, moment: datetime
) -> list[dict[str, Any]]:
    """Today's bank SMS that reached Relay late: how late, at which stage,
    and a fix only when the phone's own record proves the cause (a setting
    in force during the slow stage, on the phone's side)."""
    rows = await session.execute(
        select(
            RawEventRow.id,
            RawEventRow.occurred_at,
            RawEventRow.captured_at,
            RawEventRow.received_at,
            RawEventRow.metadata_json,
            DeviceRow.name,
        )
        .join(DeviceRow, DeviceRow.id == RawEventRow.device_id)
        .where(
            RawEventRow.collector == "sms",
            RawEventRow.received_at >= midnight.astimezone(UTC),
            RawEventRow.received_at <= moment,
        )
        .order_by(RawEventRow.received_at)
    )
    found = []
    for event_id, occurred, captured, received, metadata, device in rows.all():
        record = (metadata or {}).get("delivery")
        delay: dict[str, Any] = explain(
            _aware(occurred), _aware(captured), _aware(received), record
        )
        if not delay["late"] or delay["slowest"] is None:
            continue
        stage = next(s for s in delay["stages"] if s["stage"] == delay["slowest"])
        fixes = []
        if delay["slowest"] in PHONE_SIDE and isinstance(record, dict):
            # The state the phone was in while this stage dragged on: when
            # caught, for catching; when caught or sent, for sending.
            capture = record.get("capture") or {}
            state = (
                capture
                if delay["slowest"] == "to_app"
                else {**(record.get("send") or {}), **capture}
            )
            fixes = [
                {"cause": fix.cause, "en": fix.en, "ar": fix.ar}
                for fix in confirmed_fixes(state)
            ]
        found.append(
            {
                "key": f"late_sms:{event_id}",
                "kind": "late_sms",
                "device": str(device),
                "since": _aware(occurred).isoformat(),
                "received": _aware(received).isoformat(),
                "minutes": delay["total_seconds"] // 60,
                "stage": delay["slowest"],
                "reasons": stage["reasons"],
                "fixes": fixes,
            }
        )
    return found


async def _no_instapay(
    session: AsyncSession, midnight: datetime, moment: datetime
) -> dict[str, Any] | None:
    """InstaPay is not working as the second source:
    - a bank SMS that says it is an InstaPay transfer has had no InstaPay
      notification for INSTAPAY_MISSING (``missing``);
    - or bank SMS today, the first over INSTAPAY_QUIET old, and not one InstaPay
      notification (alone or seen with an SMS);
    - or InstaPay came earlier today but stopped: INSTAPAY_STOPPED or more bank
      SMS since the last one, the first of them INSTAPAY_QUIET old.
    Cleared once a newer SMS comes with its notification."""
    from relay.domain.sms_verification import (
        SmsDirection,
        mentions_instapay,
        parse_sms_payload,
    )

    rows = (
        await session.execute(
            select(
                RawEventRow.occurred_at, RawEventRow.payload, RawEventRow.metadata_json
            )
            .where(RawEventRow.collector == "sms", RawEventRow.occurred_at >= midnight)
            .order_by(RawEventRow.occurred_at)
        )
    ).all()
    last = max(
        (index for index, row in enumerate(rows) if _instapay(row[1], row[2])),
        default=-1,
    )
    bank = rows[last + 1 :]
    missing = []
    for occurred, payload, _ in bank:
        body = payload.get("body") if isinstance(payload, dict) else None
        parsed = parse_sms_payload(payload)
        if (
            isinstance(body, str)
            and parsed is not None
            and parsed.direction == SmsDirection.IN
            and mentions_instapay(body)
            and moment - _aware(occurred) >= INSTAPAY_MISSING
        ):
            missing.append(_aware(occurred))
    if missing:
        return {
            # A new episode later in the day is emailed again.
            "key": f"no_instapay:{missing[0].isoformat()}",
            "kind": "no_instapay",
            "count": len(missing),
            "since": missing[0].isoformat(),
            "stopped": last >= 0,
            "missing": True,
        }
    if not bank or (last >= 0 and len(bank) < INSTAPAY_STOPPED):
        return None
    first = _aware(bank[0][0])
    if moment - first < INSTAPAY_QUIET:
        return None
    return {
        "key": f"no_instapay:{midnight.date().isoformat()}",
        "kind": "no_instapay",
        "count": len(bank),
        "since": first.isoformat(),
        "stopped": last >= 0,
    }


async def _receipts_without_sms(
    session: AsyncSession, midnight: datetime, moment: datetime
) -> list[dict[str, Any]]:
    """Receipts today, waiting for review RECEIPT_WITHOUT_SMS after they came,
    from a phone whose receipts are checked against a bank SMS phone, and no
    bank SMS matched: check InstaPay before confirming."""
    from relay.domain.review_categories import suggestion
    from relay.infrastructure.bank_accounts import sms_phones_by_device

    checked = {
        device
        for device, phones in (await sms_phones_by_device(session)).items()
        if phones
    }
    if not checked:
        return []
    matched = select(SmsVerificationRow.candidate_id).where(
        SmsVerificationRow.sms_event_id.is_not(None)
    )
    rows = await session.execute(
        select(
            ReceiptCandidateRow.id,
            ReceiptCandidateRow.created_at,
            ReceiptCandidateRow.resolution_result,
            DeviceRow.name,
        )
        .join(DeviceRow, DeviceRow.id == ReceiptCandidateRow.device_id)
        .where(
            ReceiptCandidateRow.review_status == "NEEDS_REVIEW",
            ReceiptCandidateRow.hidden_reason.is_(None),
            ReceiptCandidateRow.device_id.in_(checked),
            ReceiptCandidateRow.created_at >= midnight.astimezone(UTC),
            ReceiptCandidateRow.created_at < moment - RECEIPT_WITHOUT_SMS,
            ReceiptCandidateRow.id.not_in(matched),
        )
        .order_by(ReceiptCandidateRow.created_at)
    )
    found = []
    for candidate_id, created, resolution, device in rows.all():
        resolution = resolution if isinstance(resolution, dict) else {}
        if resolution.get("old_receipt"):
            continue  # its own alert
        fields = resolution.get("fields")
        fields = fields if isinstance(fields, dict) else {}
        found.append(
            {
                "key": f"no_sms:{candidate_id}",
                "kind": "receipt_without_sms",
                "id": str(candidate_id),
                "device": str(device),
                "amount": suggestion(fields.get("amount")),
                "currency": suggestion(fields.get("currency")) or "EGP",
                "since": _aware(created).isoformat(),
            }
        )
    return found


def _instapay(payload: Any, metadata: Any) -> bool:
    sender = payload.get("sender") if isinstance(payload, dict) else None
    seen = metadata.get("instapay_seen") if isinstance(metadata, dict) else None
    return bool(seen) or "instapay" in str(sender or "").lower()


def _old_receipt(
    candidate_id: Any, created: datetime, resolution: Any, device: Any
) -> dict[str, Any]:
    from relay.domain.review_categories import suggestion

    resolution = resolution if isinstance(resolution, dict) else {}
    fields = resolution.get("fields")
    fields = fields if isinstance(fields, dict) else {}
    tag = resolution.get("old_receipt")
    tag = tag if isinstance(tag, dict) else {}
    return {
        "key": f"old:{candidate_id}",
        "kind": "old_receipt",
        "id": str(candidate_id),
        "device": str(device),
        "amount": suggestion(fields.get("amount")),
        "currency": suggestion(fields.get("currency")) or "EGP",
        "reference": suggestion(fields.get("reference_number")),
        "since": _aware(created).isoformat(),
        "reason": tag.get("kind"),
        "paid_on": tag.get("paid_on"),
        "first_seen": tag.get("first_seen"),
    }


def _money(alert: dict[str, Any]) -> str:
    try:
        return f"{float(alert['amount']):,.2f} {alert['currency']}"
    except (TypeError, ValueError):
        return "amount not read"


def _old_why(alert: dict[str, Any], zone: ZoneInfo) -> str:
    if alert.get("reason") == "reference":
        first = alert.get("first_seen")
        day = (
            datetime.fromisoformat(first).astimezone(zone).strftime("%Y-%m-%d")
            if first
            else "an earlier day"
        )
        return f"same reference as a receipt from {day}"
    return f"paid on {alert.get('paid_on')}"


def _version(value: str | None) -> tuple[int, ...]:
    """ "0.8.7" -> (0, 8, 7); anything unreadable sorts first."""
    parts: list[int] = []
    for part in str(value or "").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _sms_waiting(health: Any, moment: datetime) -> tuple[int, datetime] | None:
    """Bank SMS the phone holds but has not sent for over SMS_STUCK, as its
    last report (within the last half hour) says: the phone talks to Relay
    but its SMS do not arrive."""
    if not isinstance(health, dict):
        return None
    count, oldest = health.get("queued_events"), health.get("oldest_queued_at")
    reported = health.get("heartbeat_at") or health.get("reported_at")
    if not isinstance(count, int) or count <= 0 or not oldest or not reported:
        return None
    try:
        since = _aware(datetime.fromisoformat(str(oldest).replace("Z", "+00:00")))
        at = _aware(datetime.fromisoformat(str(reported).replace("Z", "+00:00")))
    except ValueError:
        return None
    if moment - at > SMS_PHONE_QUIET or at - since < SMS_STUCK:
        return None
    return count, since


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _gap_listed(ended: datetime, moment: datetime, zone: ZoneInfo) -> bool:
    """A phone disconnection stays listed until the end of the local day it
    ended on (change this one rule to list it for less)."""
    return ended.astimezone(zone).date() == moment.astimezone(zone).date()


def _duration(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if hours else f"{rest} min"


_GAP_CAUSES = {
    "phone_off": "the phone was off or restarted",
    "force_stopped": "the app was force-stopped",
    "app_killed": "Android closed the app",
    "no_internet": "the phone was on but could not reach Relay",
    "unknown": "cause unknown",
}


def describe(alert: dict[str, Any], zone: ZoneInfo) -> str:
    """One English line for the email."""
    since = alert.get("since")
    at = (
        datetime.fromisoformat(since).astimezone(zone).strftime("%H:%M")
        if since
        else "-"
    )
    if alert["kind"] == "silent_phone" and alert.get("waiting"):
        return (
            f"{alert['device']} (bank SMS phone): {alert['waiting']} bank SMS "
            f"waiting on the phone since {at}, not sent to Relay. Open Relay Bank "
            "SMS on the phone so it sends them."
        )
    if alert["kind"] == "silent_phone" and alert.get("bank"):
        return (
            f"{alert['device']} (bank SMS phone): no contact since {at}, so bank "
            "SMS and InstaPay notifications are not reaching Relay. Check it is on "
            "and online, open Relay Bank SMS, and set its battery to Unrestricted."
        )
    if alert["kind"] == "silent_phone":
        why = health_words(alert.get("health"))
        return (
            f"{alert['device']}: no contact since {at} ({why}). "
            "Open Relay Receipts, tap Sync now, and set its battery to Unrestricted."
        )
    if alert["kind"] == "phone_gap":
        until = datetime.fromisoformat(alert["until"]).astimezone(zone)
        line = (
            f"{alert['device']}: no contact from {at} to {until:%H:%M} "
            f"({_GAP_CAUSES.get(alert['cause'], _GAP_CAUSES['unknown'])})."
        )
        fixes = " ".join(fix["en"] for fix in alert.get("fixes") or [])
        return f"{line} {fixes}" if fixes else line
    if alert["kind"] == "old_app":
        return (
            f"{alert['device']} runs Relay Receipts {alert['version']}; other phones "
            f"run {alert['latest']}. Install the update on it from the portal's "
            "Download apps page."
        )
    if alert["kind"] == "rejected_with_sms":
        return (
            f"A rejected receipt shows {_money(alert)}, and the bank SMS for that "
            f"amount at {at} is still unused. Check the Rejected page: if the "
            "receipt is real, bring it back to Review."
        )
    if alert["kind"] == "no_instapay" and alert.get("access_off"):
        return (
            f"Relay Bank SMS on {alert['device']} can no longer read InstaPay "
            "notifications: open it on the phone and turn on notification access "
            "(if the switch is grey: App info > ⋮ > Allow restricted settings)."
        )
    if alert["kind"] == "no_instapay" and alert.get("disconnected"):
        return (
            f"Relay Bank SMS on {alert['device']} has notification access but its "
            "InstaPay reader is not connected. On the phone, turn Relay Bank SMS's "
            "notification access off and on again."
        )
    if alert["kind"] == "no_instapay" and alert.get("missing"):
        return (
            f"InstaPay is not confirming: {alert['count']} InstaPay bank SMS since "
            f"{at} came without InstaPay's notification. On the bank SMS phone, "
            "open Relay Bank SMS, turn its notification access off and on, and "
            "check InstaPay's own notifications are on."
        )
    if alert["kind"] == "receipt_without_sms":
        return (
            f"Receipt {_money(alert)} from {alert['device']} at {at}: no bank SMS "
            "after 15 minutes. Check in the InstaPay app that the money arrived "
            "before confirming it."
        )
    if alert["kind"] == "no_instapay" and alert.get("stopped"):
        return (
            f"InstaPay notifications stopped at {at}: {alert['count']} bank SMS "
            "since then came without one. On the bank SMS phone, open Relay Bank "
            "SMS and check its notification access."
        )
    if alert["kind"] == "no_instapay":
        return (
            f"The bank SMS phone sent {alert['count']} bank SMS today but no "
            "InstaPay notification. Give Relay Bank SMS notification access on it "
            "(Settings > Apps > Special access > Notification access)."
        )
    if alert["kind"] == "old_receipt":
        return (
            f"Old receipt shown again on {alert['device']} at {at}: {_money(alert)}, "
            f"{_old_why(alert, zone)}. It was not confirmed; check it in Review."
        )
    if alert["kind"] == "late_sms":
        fixes = " ".join(fix["en"] for fix in alert.get("fixes") or [])
        return (
            f"Bank SMS at {at} on {alert['device']} reached Relay "
            f"{_duration(alert['minutes'])} late, "
            f"{STAGE_WORDS.get(alert['stage'], alert['stage'])}."
            + (f" Fix: {fixes}" if fixes else "")
        )
    return (
        f"Bank SMS {alert['amount']} {alert['currency']} at {at}: no receipt matches "
        "it. Check that the photo reached the cashier phone and Relay."
    )


async def check_alerts(settings: Settings, now: datetime | None = None) -> int:
    """Email warnings not emailed before, company by company (each company's
    own warnings); returns how many were sent."""
    from relay.infrastructure.database import Database
    from relay.infrastructure.tenancy import for_each_company

    moment = now or datetime.now(UTC)
    database = Database(settings)
    try:
        return sum(
            await for_each_company(
                database, lambda: _check_company(database, settings, moment)
            )
        )
    finally:
        await database.close()


async def _check_company(database: Any, settings: Settings, moment: datetime) -> int:
    from relay.infrastructure.email_settings import (
        get_setting,
        mail_config,
        put_setting,
    )
    from relay.infrastructure.mailer import SmtpMailer

    zone = ZoneInfo(settings.receipt_timezone)
    async with database.session() as session:
        alerts = await current_alerts(session, settings, moment)
        row = await get_setting(session, SENT_KEY)
        sent: dict[str, str] = {}
        if row is not None:
            try:
                loaded = json.loads(row.value)
                sent = loaded if isinstance(loaded, dict) else {}
            except ValueError:
                sent = {}
        fresh = [alert for alert in alerts if alert["key"] not in sent]
        config = await mail_config(session, settings)
        if not fresh or config is None or not config.report_email:
            return 0
        lines = [describe(alert, zone) for alert in fresh]
        text = "Relay needs attention:\n\n" + "\n".join(f"- {line}" for line in lines)
        html = render_email(fresh, zone, moment)
        await SmtpMailer(config).send_report(
            config.report_email,
            f"Relay: {len(fresh)} warning(s)",
            text,
            html,
            None,
        )
        # Remember for two days; older keys are dropped.
        keep = moment - timedelta(days=2)
        sent = {
            key: at for key, at in sent.items() if datetime.fromisoformat(at) >= keep
        } | {alert["key"]: moment.isoformat() for alert in fresh}
        value = json.dumps(sent)
        await put_setting(session, SENT_KEY, value)
        await session.commit()
        return len(fresh)


def render_email(alerts: list[dict[str, Any]], zone: ZoneInfo, moment: datetime) -> str:
    """The warnings email, in the same look as the daily report."""
    from relay.infrastructure import email_layout as layout

    def clock(alert: dict[str, Any]) -> str:
        since = alert.get("since")
        return (
            datetime.fromisoformat(since).astimezone(zone).strftime("%H:%M")
            if since
            else "never"
        )

    phones = [alert for alert in alerts if alert["kind"] == "silent_phone"]
    gaps = [alert for alert in alerts if alert["kind"] == "phone_gap"]
    texts = [alert for alert in alerts if alert["kind"] == "sms_without_receipt"]
    old = [alert for alert in alerts if alert["kind"] == "old_receipt"]
    rejected = [alert for alert in alerts if alert["kind"] == "rejected_with_sms"]
    instapay = [alert for alert in alerts if alert["kind"] == "no_instapay"]
    sections = []
    if instapay:
        sections.append(
            layout.section_head(
                "No InstaPay notifications", len(instapay), dot=layout.TONES["bad"][0]
            )
            + layout.note(" ".join(describe(alert, zone) for alert in instapay))
        )
    if phones:
        sections.append(
            layout.section_head(
                "Silent phones", len(phones), dot=layout.TONES["bad"][0]
            )
            + "<div style='margin-top:14px'>"
            + layout.table(
                ("Phone", "Last contact", "Why"),
                [
                    (
                        str(alert["device"]),
                        clock(alert),
                        health_words(alert.get("health")),
                    )
                    for alert in phones
                ],
            )
            + "</div>"
            + layout.note(
                "On the phone: open Relay Receipts, tap Sync now, and set its "
                "battery to Unrestricted."
            )
        )
    if gaps:
        sections.append(
            layout.section_head(
                "Phone disconnections", len(gaps), dot=layout.TONES["bad"][0]
            )
            + "<div style='margin-top:14px'>"
            + layout.table(
                ("Phone", "From", "To", "Why"),
                [
                    (
                        str(alert["device"]),
                        clock(alert),
                        datetime.fromisoformat(alert["until"])
                        .astimezone(zone)
                        .strftime("%H:%M"),
                        _GAP_CAUSES.get(alert["cause"], _GAP_CAUSES["unknown"]),
                    )
                    for alert in gaps
                ],
            )
            + "</div>"
            + "".join(
                layout.note(f"{alert['device']}: {fix['en']}")
                for alert in gaps
                for fix in alert.get("fixes") or []
            )
        )
    if texts:
        sections.append(
            layout.section_head(
                "Bank SMS with no receipt", len(texts), dot=layout.TONES["warn"][0]
            )
            + "<div style='margin-top:14px'>"
            + layout.table(
                ("Amount", "Arrived"),
                [
                    (f"{float(alert['amount']):,.2f} {alert['currency']}", clock(alert))
                    for alert in texts
                ],
                right=(0,),
            )
            + "</div>"
            + layout.note(
                "Check that the receipt photo reached the cashier phone and Relay."
            )
        )
    if old:
        sections.append(
            layout.section_head(
                "Old receipts shown again", len(old), dot=layout.TONES["bad"][0]
            )
            + "<div style='margin-top:14px'>"
            + layout.table(
                ("Amount", "Phone", "Arrived", "Why"),
                [
                    (
                        _money(alert),
                        str(alert["device"]),
                        clock(alert),
                        _old_why(alert, zone),
                    )
                    for alert in old
                ],
                right=(0,),
            )
            + "</div>"
            + layout.note(
                "Not confirmed. Open Review: if it is a copy of an old receipt, "
                "reject it."
            )
        )
    if rejected:
        sections.append(
            layout.section_head(
                "Rejected, but the bank SMS is unused",
                len(rejected),
                dot=layout.TONES["bad"][0],
            )
            + "<div style='margin-top:14px'>"
            + layout.table(
                ("Amount", "SMS at"),
                [(_money(alert), clock(alert)) for alert in rejected],
                right=(0,),
            )
            + "</div>"
            + layout.note(
                "The money arrived but its receipt was rejected. Open the Rejected "
                "page and bring the receipt back to Review if it is real."
            )
        )
    late = [alert for alert in alerts if alert["kind"] == "late_sms"]
    if late:
        sections.append(
            layout.section_head(
                "Bank SMS that arrived late", len(late), dot=layout.TONES["warn"][0]
            )
            + "<div style='margin-top:14px'>"
            + layout.table(
                ("Phone", "SMS at", "Late by", "Where", "Fix"),
                [
                    (
                        str(alert["device"]),
                        clock(alert),
                        _duration(alert["minutes"]),
                        STAGE_WORDS.get(alert["stage"], alert["stage"]),
                        " ".join(fix["en"] for fix in alert["fixes"]) or "-",
                    )
                    for alert in late
                ],
            )
            + "</div>"
        )
    local = moment.astimezone(zone)
    return layout.page(
        kind="Warnings",
        stamp=f"{local:%Y-%m-%d %H:%M}",
        badge=("NEEDS ATTENTION", "bad"),
        title=f"{len(alerts)} warning{'s' if len(alerts) != 1 else ''}",
        subtitle="Each warning is sent once. Today's list is on the dashboard.",
        sections=sections,
    )
