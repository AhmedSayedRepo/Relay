"""InstaPay app notifications as a second source next to the bank SMS: one
record per transfer when both arrive."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.test_events import event, headers, provision


def _at(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


async def _send(client, bundle, *, sender, body, rule, moment):
    item = event(bundle["installation_id"], sender=sender, body=body)
    item["metadata"] = {"rule_id": rule}
    item["occurred_at"] = item["captured_at"] = _at(moment)
    response = await client.post(
        "/api/v1/device/events/batch", headers=headers(bundle), json={"events": [item]}
    )
    assert response.status_code == 200, response.text
    return response.json()["results"][0]["status"]


async def _bodies(client, auth_headers, device):
    listed = await client.get(
        f"/api/v1/events?device_id={device['id']}&collector=sms", headers=auth_headers
    )
    return sorted(item["payload"]["body"] for item in listed.json()["items"])


NOTICE = "You have received 820.00 EGP from fonpn@instapay"
SMS = "notice: IPN transfer received with amount of EGP 820.00 on 3761 at 10:42 AM"


@pytest.mark.asyncio
async def test_notification_alone_is_kept_and_a_later_sms_replaces_it(
    client, auth_headers
):
    device, bundle = await provision(client, auth_headers, "instapay-phone")
    now = datetime.now(UTC)
    first = await _send(
        client, bundle, sender="InstaPay", body=NOTICE, rule="instapay-app", moment=now
    )
    assert first == "accepted"
    assert await _bodies(client, auth_headers, device) == [NOTICE]
    # The bank SMS for the same transfer arrives two minutes later: one record.
    later = await _send(
        client,
        bundle,
        sender="ALERT-QNB",
        body=SMS,
        rule="generic-alert",
        moment=now + timedelta(minutes=2),
    )
    assert later == "accepted"
    assert await _bodies(client, auth_headers, device) == [SMS]


@pytest.mark.asyncio
async def test_notification_after_its_sms_is_not_stored_twice(client, auth_headers):
    device, bundle = await provision(client, auth_headers, "instapay-phone-2")
    now = datetime.now(UTC)
    await _send(
        client, bundle, sender="ALERT-QNB", body=SMS, rule="generic-alert", moment=now
    )
    status = await _send(
        client,
        bundle,
        sender="InstaPay",
        body=NOTICE,
        rule="instapay-app",
        moment=now + timedelta(minutes=1),
    )
    assert status == "duplicate"
    assert await _bodies(client, auth_headers, device) == [SMS]
    # Another sender cannot use the InstaPay rule.
    other = event(bundle["installation_id"], sender="Fake", body=NOTICE)
    other["metadata"] = {"rule_id": "instapay-app"}
    response = await client.post(
        "/api/v1/device/events/batch", headers=headers(bundle), json={"events": [other]}
    )
    assert response.json()["results"][0]["status"] == "rejected"


@pytest.mark.asyncio
async def test_notification_fourteen_minutes_after_its_sms_is_the_same_transfer(
    client, auth_headers
):
    device, bundle = await provision(client, auth_headers, "instapay-phone-3")
    now = datetime.now(UTC)
    # In the past: events dated in the future are rejected.
    await _send(
        client,
        bundle,
        sender="ALERT-QNB",
        body=SMS,
        rule="generic-alert",
        moment=now - timedelta(minutes=14),
    )
    status = await _send(
        client, bundle, sender="InstaPay", body=NOTICE, rule="instapay-app", moment=now
    )
    assert status == "duplicate"
    assert await _bodies(client, auth_headers, device) == [SMS]


def test_the_source_says_who_showed_the_transfer() -> None:
    from relay.application.sms_verification import sms_source

    assert sms_source("CIB", False) == "bank"
    assert sms_source("CIB", True) == "both"
    assert sms_source("InstaPay", False) == "instapay"


def test_an_instapay_notice_needs_only_one_clear_amount() -> None:
    from decimal import Decimal

    from relay.domain.sms_verification import SmsDirection, parse_bank_sms

    def read(body: str, sender: str | None = "InstaPay"):
        parsed = parse_bank_sms(body, sender)
        return None if parsed is None else (parsed.amount, parsed.direction)

    money_in = SmsDirection.IN
    # New wording without a "received" word still counts, from InstaPay only.
    assert read("تم تحويل 500 جنيه إلى حسابك من أحمد") == (Decimal("500.00"), money_in)
    assert read("Ahmed → you: EGP 1,250.50") == (Decimal("1250.50"), money_in)
    assert read("Ahmed → you: 1,250.50") == (Decimal("1250.50"), money_in)
    assert read("تم تحويل 500 جنيه إلى حسابك من أحمد", "CIB") is None
    # Money out, requests, failures and unclear amounts are not money in.
    assert read("You sent 300.00 EGP to Ahmed")[1] == SmsDirection.OUT
    assert read("حولت 300 جنيه لأحمد")[1] == SmsDirection.OUT
    assert read("Ahmed sent you 300.00 EGP") == (Decimal("300.00"), money_in)
    assert read("أحمد حول لك 300 جنيه") == (Decimal("300.00"), money_in)
    assert read("Ahmed requested 300.00 EGP from you") is None
    assert read("طلب دفع 300 جنيه من أحمد") is None
    assert read("Transfer of 300.00 EGP failed") is None
    assert read("Ahmed sent you money") is None
    assert read("500 EGP from Ahmed, 20 EGP cashback") is None
    assert read("Transfer 12:30 on 1/12/2026 ref 4455") is None
    # The usual wording reads as before.
    assert read(NOTICE) == (Decimal("820.00"), money_in)


@pytest.mark.asyncio
async def test_a_reworded_notice_still_pairs_with_its_sms(client, auth_headers):
    device, bundle = await provision(client, auth_headers, "instapay-phone-4")
    now = datetime.now(UTC)
    await _send(
        client, bundle, sender="ALERT-QNB", body=SMS, rule="generic-alert", moment=now
    )
    status = await _send(
        client,
        bundle,
        sender="InstaPay",
        body="تم تحويل 820.00 جنيه إلى حسابك من أحمد",
        rule="instapay-app",
        moment=now + timedelta(minutes=1),
    )
    assert status == "duplicate"
    assert await _bodies(client, auth_headers, device) == [SMS]
