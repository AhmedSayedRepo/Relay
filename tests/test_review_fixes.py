"""Fixes from the 2026-11-28 rules review."""

from datetime import UTC, timedelta
from uuid import UUID

import pytest

from relay.infrastructure import cli, image_filter
from relay.infrastructure.cli import (
    auto_confirm,
    hide_non_receipts,
    model_suggest,
    run_steps,
    unhide_receipt_like,
)
from relay.infrastructure.processing_models import ReceiptCandidateRow
from tests.test_auto_confirm import (
    FakeReader,
    _link_sms,
    _now,
    _read_and_confirm,
    _text,
)
from tests.test_evidence_backend import run_receipt
from tests.test_sms_verification import _send_sms

SMS = "notice: You have received EGP {} via InstaPay"
# A bank SMS that does not say it is InstaPay.
PLAIN_SMS = "notice: You have received EGP {} in your account"


async def _edit(app, candidate, change) -> None:
    async with app.state.database.session() as session:
        row = await session.get(ReceiptCandidateRow, UUID(candidate["id"]))
        change(row)
        await session.commit()


async def _row(app, candidate):
    async with app.state.database.session() as session:
        row = await session.get(ReceiptCandidateRow, UUID(candidate["id"]))
        return (
            row.review_status,
            row.hidden_reason,
            dict(row.resolution_result or {}),
        )


def _no_reference(row) -> None:
    resolution = dict(row.resolution_result)
    fields = dict(resolution["fields"])
    fields["reference_number"] = {
        **fields["reference_number"],
        "value": None,
        "candidates": [],
    }
    row.resolution_result = resolution | {"fields": fields}


async def test_two_copies_of_one_receipt_are_never_both_confirmed(
    client, auth_headers, app
):
    from relay.infrastructure.event_models import RawEventRow

    # First a third receipt with the same amount and no reference, then the
    # same receipt (one reference) sent twice. Two bank SMS of that amount.
    other, _ = await run_receipt(client, auth_headers, app, "copies-c")
    first, _ = await run_receipt(client, auth_headers, app, "copies-a")
    second, _ = await run_receipt(client, auth_headers, app, "copies-b")
    bundle = await _link_sms(client, auth_headers, [other, first, second], "copies")
    # All on one Cairo day: just after midnight, 30 minutes ago is yesterday.
    base = _now()
    if base.hour == 0 and base.minute < 31:
        base -= timedelta(hours=1)
    async with app.state.database.session() as session:
        for minutes, candidate in ((30, other), (20, first), (10, second)):
            row = await session.get(ReceiptCandidateRow, UUID(candidate["id"]))
            event = await session.get(RawEventRow, row.raw_event_id)
            event.occurred_at = base - timedelta(minutes=minutes)
        await session.commit()
    for minutes in (1, 2):
        await _send_sms(
            client, bundle, SMS.format("1130.00"), base - timedelta(minutes=minutes)
        )
    await model_suggest(
        app.state.database,
        app.state.object_storage,
        FakeReader(
            {"amount": "1130.00", "currency": "EGP", "reference_number": "173791304909"}
        ),
        10,
    )
    await _text(app)
    await _edit(app, other, _no_reference)
    counts = await auto_confirm(
        app.state.database, app.state.object_storage, app.state.settings
    )
    statuses = [(await _row(app, item))[0] for item in (first, second)]
    # Before: each copy compared itself with the third receipt only, and both
    # were confirmed by the two SMS.
    assert statuses.count("AUTO_ACCEPTED") == 1 and counts["sms_day"] <= 2
    assert "REJECTED" in statuses


async def test_one_failing_step_does_not_stop_the_rest() -> None:
    ran = []

    async def broken() -> None:
        raise RuntimeError("down")

    async def confirm() -> None:
        ran.append("auto_confirm")

    failed = await run_steps([("clip_pass", broken), ("auto_confirm", confirm)])
    assert failed == ["clip_pass"] and ran == ["auto_confirm"]


async def test_an_unreadable_receipt_clip_sees_stays_in_review(
    client, auth_headers, app, monkeypatch
):
    candidate, _ = await run_receipt(client, auth_headers, app, "cracked")

    def mark(row) -> None:
        row.machine_result = dict(row.machine_result or {}) | {
            image_filter.KEY: {"verdict": "receipt", "receipt": 0.9}
        }
        row.resolution_result = dict(row.resolution_result or {}) | {
            "retry_read": {"state": "failed", "hidden_as": "not_a_receipt"}
        }

    await _edit(app, candidate, mark)
    monkeypatch.setattr(cli, "_clear_non_receipt", lambda row: True)
    await hide_non_receipts(app.state.database)
    assert (await _row(app, candidate))[1] is None
    # A shop bill is still hidden: CLIP only keeps unread receipts.
    monkeypatch.setattr(cli, "_shop_invoice", lambda row: True)
    await hide_non_receipts(app.state.database)
    assert (await _row(app, candidate))[1] == "shop_invoice"


async def test_a_failed_transfer_is_not_brought_back(
    client, auth_headers, app, monkeypatch
):
    candidate, _ = await run_receipt(client, auth_headers, app, "failed-one")

    def rejected(row) -> None:
        row.review_status = "REJECTED"
        row.resolution_result = dict(row.resolution_result or {}) | {
            "rejected_reason": "not_completed"
        }
        row.machine_result = dict(row.machine_result or {}) | {
            "ppocr_v6": {"text": "x"}
        }

    await _edit(app, candidate, rejected)
    monkeypatch.setattr(cli, "_helper_receipt", lambda helper: True)
    monkeypatch.setattr(cli, "_helper_read", lambda machine: {"text": "x"})
    assert await unhide_receipt_like(app.state.database) == 0
    assert (await _row(app, candidate))[0] == "REJECTED"


async def test_why_a_receipt_waits_is_noted_and_cleared(client, auth_headers, app):
    candidate, _ = await run_receipt(client, auth_headers, app, "why-wait")
    bundle = await _link_sms(client, auth_headers, [candidate], "why-wait-ph")
    values = {"amount": "777.00", "currency": "EGP", "reference_number": "880492013227"}
    await _read_and_confirm(app, values)
    _, _, resolution = await _row(app, candidate)
    assert resolution["waiting_for"]["reason"] == "no_sms"
    await _send_sms(client, bundle, SMS.format("777.00"), _now())
    await auto_confirm(app.state.database, app.state.object_storage, app.state.settings)
    status, _, resolution = await _row(app, candidate)
    assert status == "AUTO_ACCEPTED" and "waiting_for" not in resolution


@pytest.mark.parametrize("seen", [False, True])
async def test_no_instapay_notifications_alert(client, auth_headers, app, seen):
    from relay.infrastructure.alerts import current_alerts, describe

    candidate, _ = await run_receipt(client, auth_headers, app, f"insta-{seen}")
    bundle = await _link_sms(client, auth_headers, [candidate], f"insta-ph-{seen}")
    # Yesterday morning: today's 10:00 is still in the future before 10:00.
    morning = (_now() - timedelta(days=1)).replace(hour=10, minute=0, second=0)
    await _send_sms(client, bundle, SMS.format("500.00"), morning)
    if seen:
        from sqlalchemy import select

        from relay.infrastructure.event_models import RawEventRow

        async with app.state.database.session() as session:
            for event in await session.scalars(
                select(RawEventRow).where(RawEventRow.collector == "sms")
            ):
                event.metadata_json = dict(event.metadata_json or {}) | {
                    "instapay_seen": True
                }
            await session.commit()
    async with app.state.database.session() as session:
        alerts = await current_alerts(
            session, app.state.settings, morning.replace(hour=14)
        )
    found = [alert for alert in alerts if alert["kind"] == "no_instapay"]
    if seen:
        assert found == []
    else:
        assert found and found[0]["count"] == 1
        assert "notification access" in describe(found[0], morning.tzinfo)


async def test_instapay_that_stopped_mid_day_is_flagged(client, auth_headers, app):
    """InstaPay came in the morning, then three bank SMS without it: its
    notification access probably went off (an app too old to say so)."""
    from sqlalchemy import select

    from relay.infrastructure.alerts import current_alerts, describe
    from relay.infrastructure.event_models import RawEventRow

    candidate, _ = await run_receipt(client, auth_headers, app, "insta-stop")
    bundle = await _link_sms(client, auth_headers, [candidate], "insta-stop-ph")
    day = (_now() - timedelta(days=1)).replace(hour=9, minute=0, second=0)
    for minutes, amount in (
        (0, "100.00"),
        (60, "200.00"),
        (90, "300.00"),
        (120, "400.00"),
    ):
        await _send_sms(
            client, bundle, PLAIN_SMS.format(amount), day + timedelta(minutes=minutes)
        )
    async with app.state.database.session() as session:
        first = await session.scalar(
            select(RawEventRow)
            .where(RawEventRow.collector == "sms")
            .order_by(RawEventRow.occurred_at)
        )
        first.metadata_json = dict(first.metadata_json or {}) | {"instapay_seen": True}
        await session.commit()

    async def found(hour: int, minute: int = 0):
        async with app.state.database.session() as session:
            alerts = await current_alerts(
                session, app.state.settings, day.replace(hour=hour, minute=minute)
            )
        return [alert for alert in alerts if alert["kind"] == "no_instapay"]

    assert await found(12, 30) == []  # the first without InstaPay is under 3 hours old
    [alert] = await found(13, 30)
    assert alert["stopped"] is True and alert["count"] == 3
    assert "stopped at 10:00" in describe(alert, day.tzinfo)


async def test_an_instapay_sms_without_its_notification_is_flagged_at_once(
    client, auth_headers, app
):
    """A bank SMS that says InstaPay, and no InstaPay notification 10 minutes
    later: flagged with one SMS; cleared when a newer one comes with it."""
    from sqlalchemy import select

    from relay.infrastructure.alerts import current_alerts, describe
    from relay.infrastructure.event_models import RawEventRow

    candidate, _ = await run_receipt(client, auth_headers, app, "insta-miss")
    bundle = await _link_sms(client, auth_headers, [candidate], "insta-miss-ph")
    day = (_now() - timedelta(days=1)).replace(hour=9, minute=0, second=0)
    await _send_sms(client, bundle, SMS.format("150.00"), day)

    async def found(hour: int, minute: int = 0):
        async with app.state.database.session() as session:
            alerts = await current_alerts(
                session, app.state.settings, day.replace(hour=hour, minute=minute)
            )
        return [alert for alert in alerts if alert["kind"] == "no_instapay"]

    assert await found(9, 5) == []  # InstaPay may still come
    [alert] = await found(9, 12)
    assert alert["missing"] is True and alert["count"] == 1
    assert "not confirming" in describe(alert, day.tzinfo)
    # A newer InstaPay SMS that came with its notification: working again.
    await _send_sms(client, bundle, SMS.format("160.00"), day + timedelta(minutes=20))
    async with app.state.database.session() as session:
        newest = await session.scalar(
            select(RawEventRow)
            .where(RawEventRow.collector == "sms")
            .order_by(RawEventRow.occurred_at.desc())
        )
        newest.metadata_json = dict(newest.metadata_json or {}) | {
            "instapay_seen": True
        }
        await session.commit()
    assert await found(9, 40) == []


async def test_a_receipt_without_its_bank_sms_is_flagged_after_15_minutes(
    client, auth_headers, app
):
    from relay.infrastructure.alerts import current_alerts, describe

    candidate, _ = await run_receipt(client, auth_headers, app, "no-sms-rc")
    async with app.state.database.session() as session:
        row = await session.get(ReceiptCandidateRow, UUID(candidate["id"]))
        created = row.created_at
        created = created if created.tzinfo else created.replace(tzinfo=UTC)

    async def found(after: timedelta):
        async with app.state.database.session() as session:
            alerts = await current_alerts(session, app.state.settings, created + after)
        return [a for a in alerts if a["kind"] == "receipt_without_sms"]

    # No bank SMS phone checks this phone's receipts: nothing to wait for.
    assert await found(timedelta(minutes=20)) == []
    await _link_sms(client, auth_headers, [candidate], "no-sms-ph")
    assert await found(timedelta(minutes=10)) == []
    [alert] = await found(timedelta(minutes=20))
    assert alert["id"] == candidate["id"]
    assert "no bank SMS" in describe(alert, UTC)


async def test_a_bank_phone_that_lost_instapay_access_is_flagged(
    client, auth_headers, app
):
    from relay.infrastructure.alerts import current_alerts, describe
    from relay.infrastructure.models import DeviceRow

    candidate, _ = await run_receipt(client, auth_headers, app, "insta-off")
    async with app.state.database.session() as session:
        phone = await session.get(DeviceRow, UUID(candidate["device_id"]))
        phone.health = {"instapay_allowed": False, "sms_allowed": True}
        name = phone.name
        await session.commit()
    async with app.state.database.session() as session:
        alerts = await current_alerts(session, app.state.settings, _now())
    [alert] = [alert for alert in alerts if alert["kind"] == "no_instapay"]
    assert alert["access_off"] is True and alert["device"] == name
    assert "Allow restricted settings" in describe(alert, _now().tzinfo)
    # Access on, but the reader not connected (0.9.9+).
    async with app.state.database.session() as session:
        phone = await session.get(DeviceRow, UUID(candidate["device_id"]))
        phone.health = {"instapay_allowed": True, "instapay_connected": False}
        await session.commit()
    async with app.state.database.session() as session:
        alerts = await current_alerts(session, app.state.settings, _now())
    [alert] = [alert for alert in alerts if alert["kind"] == "no_instapay"]
    assert alert["disconnected"] is True and alert["access_off"] is False
    assert "off and on again" in describe(alert, _now().tzinfo)
