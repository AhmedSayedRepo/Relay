"""The delivery record a bank SMS phone sends beside each SMS: when each stage
happened and the phone's state, kept with the event; a broken one never costs
the SMS."""

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient

from tests.test_events import event, headers, provision

BATCH = "/api/v1/device/events/batch"


def trace(**extra: Any) -> dict[str, Any]:
    now = datetime.now(UTC)
    value: dict[str, Any] = {
        "source": "inbox",
        "trigger": "sync",
        "sms_center_at": (now - timedelta(hours=3)).isoformat(),
        "phone_received_at": (now - timedelta(hours=3)).isoformat(),
        "capture": {"screen_on": False, "idle": True, "network": "wifi"},
        "attempt_count": 1,
        "sent_at": now.isoformat(),
    }
    value.update(extra)
    return value


async def stored_metadata(
    client: AsyncClient, auth: dict[str, str], device_id: str
) -> dict[str, Any]:
    listing = await client.get(
        f"/api/v1/events?device_id={device_id}&limit=1", headers=auth
    )
    metadata: dict[str, Any] = listing.json()["items"][0]["metadata"]
    return metadata


@pytest.mark.asyncio
async def test_delivery_stored_in_metadata(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    device, bundle = await provision(client, auth_headers, "trace-stored")
    item = event(bundle["installation_id"]) | {"delivery": trace()}
    sent = await client.post(BATCH, headers=headers(bundle), json={"events": [item]})
    assert sent.json()["results"][0]["status"] == "accepted"
    delivery = (await stored_metadata(client, auth_headers, device["id"]))["delivery"]
    assert delivery["source"] == "inbox"
    assert delivery["trigger"] == "sync"
    assert delivery["capture"] == {"screen_on": False, "idle": True, "network": "wifi"}
    assert delivery["attempt_count"] == 1


@pytest.mark.asyncio
async def test_delivery_not_part_of_hash(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    """A retry carries one more failed attempt: still the same SMS."""
    _, bundle = await provision(client, auth_headers, "trace-retry")
    item = event(bundle["installation_id"])
    first = item | {"delivery": trace(attempt_count=1)}
    again = item | {"delivery": trace(attempt_count=2)}
    await client.post(BATCH, headers=headers(bundle), json={"events": [first]})
    retried = await client.post(
        BATCH, headers=headers(bundle), json={"events": [again]}
    )
    assert retried.json()["results"][0]["status"] == "duplicate"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        "not an object",
        {"source": "inbox", "padding": "x" * 5000},
        {"sms_center_at": "yesterday", "source": "teleport"},
    ],
)
async def test_bad_delivery_dropped_event_kept(
    client: AsyncClient, auth_headers: dict[str, str], bad: Any
) -> None:
    device, bundle = await provision(client, auth_headers, f"trace-bad-{len(str(bad))}")
    item = event(bundle["installation_id"]) | {"delivery": bad}
    sent = await client.post(BATCH, headers=headers(bundle), json={"events": [item]})
    assert sent.json()["results"][0]["status"] == "accepted"
    assert "delivery" not in await stored_metadata(client, auth_headers, device["id"])


@pytest.mark.asyncio
async def test_unknown_keys_trimmed(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    device, bundle = await provision(client, auth_headers, "trace-trim")
    item = event(bundle["installation_id"]) | {
        "delivery": trace(
            body="secret text",
            capture={"screen_on": True, "body": "secret", "bucket": "rare"},
            attempts=[
                {"at": datetime.now(UTC).isoformat(), "result": "no_network"},
                {"at": "bad", "result": "no_network"},
                {"at": datetime.now(UTC).isoformat(), "result": "made_up"},
            ],
        )
    }
    await client.post(BATCH, headers=headers(bundle), json={"events": [item]})
    delivery = (await stored_metadata(client, auth_headers, device["id"]))["delivery"]
    assert "body" not in delivery
    assert delivery["capture"] == {"screen_on": True, "bucket": "rare"}
    assert [a["result"] for a in delivery["attempts"]] == ["no_network"]


# --- Explaining a delay (stages and reasons) ------------------------------

from relay.domain.delivery import explain  # noqa: E402

T0 = datetime(2026, 12, 18, 10, 44, tzinfo=UTC)  # 12:44 Cairo


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def iso(minutes: float) -> str:
    return at(minutes).isoformat()


def stage(result: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(s for s in result["stages"] if s["stage"] == name)
    return found


def test_sms_caught_late_from_inbox_after_app_was_closed() -> None:
    result = explain(
        at(0),
        at(166),
        at(170),
        {
            "source": "inbox",
            "trigger": "sync",
            "sms_center_at": iso(0),
            "phone_received_at": iso(0.1),
            "capture": {"app_started_at": iso(165), "unrestricted": False},
            "exits": [{"at": iso(20), "reason": "low_memory"}],
            "attempt_count": 1,
            "sent_at": iso(169.9),
        },
    )
    assert result["late"] is True
    assert result["total_seconds"] == 170 * 60
    assert result["slowest"] == "to_app"
    reasons = stage(result, "to_app")["reasons"]
    assert "caught_from_inbox" in reasons
    assert "app_was_not_running" in reasons
    assert "app_closed_low_memory" in reasons
    assert "battery_optimized" in reasons
    assert stage(result, "to_phone")["reasons"] == []


def test_sms_reached_phone_late() -> None:
    result = explain(
        at(0),
        at(170),
        at(170.1),
        {
            "source": "live",
            "trigger": "receiver",
            "sms_center_at": iso(0),
            "phone_received_at": iso(169.9),
            "sent_at": iso(170.05),
        },
    )
    assert result["slowest"] == "to_phone"
    assert stage(result, "to_phone")["reasons"] == ["carrier_or_no_signal"]
    assert stage(result, "to_app")["reasons"] == []


def test_upload_failed_several_times() -> None:
    result = explain(
        at(0),
        at(0.1),
        at(60),
        {
            "source": "live",
            "phone_received_at": iso(0),
            "attempts": [
                {"at": iso(1), "result": "no_network"},
                {"at": iso(20), "result": "timeout"},
                {"at": iso(40), "result": "no_network"},
            ],
            "attempt_count": 4,
            "sent_at": iso(59.9),
            "capture": {"network": "none"},
        },
    )
    assert result["slowest"] == "to_send"
    reasons = stage(result, "to_send")["reasons"]
    assert reasons[0] == "failed_attempts_3"
    assert "upload_no_network" in reasons and "upload_timeout" in reasons
    assert "no_network" in reasons


def test_upload_job_held_back_by_android() -> None:
    result = explain(
        at(0),
        at(0.1),
        at(45),
        {
            "source": "live",
            "phone_received_at": iso(0),
            "queued_at": iso(0.1),
            "attempt_count": 1,
            "sent_at": iso(45),
            "capture": {"idle": True},
        },
    )
    reasons = stage(result, "to_send")["reasons"]
    assert "upload_job_deferred" in reasons and "doze" in reasons


def test_event_without_record_splits_in_two() -> None:
    result = explain(at(0), at(170), at(170.01), None)
    assert [s["stage"] for s in result["stages"]] == ["to_app", "to_send"]
    assert stage(result, "to_app")["reasons"] == ["no_delivery_record"]
    assert result["slowest"] == "to_app"


def test_fast_sms_is_not_late() -> None:
    result = explain(at(0), at(0.05), at(0.1), {"source": "live", "sent_at": iso(0.1)})
    assert result["late"] is False
    assert result["slowest"] is None
    assert all(s["reasons"] == [] for s in result["stages"])


@pytest.mark.asyncio
async def test_bank_sms_rows_carry_delay(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    _, bundle = await provision(client, auth_headers, "trace-page")
    now = datetime.now(UTC)
    item = event(bundle["installation_id"])
    item["occurred_at"] = (now - timedelta(hours=2)).isoformat()
    item["delivery"] = {
        "source": "inbox",
        "phone_received_at": (now - timedelta(hours=2)).isoformat(),
        "sent_at": now.isoformat(),
    }
    await client.post(BATCH, headers=headers(bundle), json={"events": [item]})
    page = await client.get("/api/v1/bank-sms", headers=auth_headers)
    row = page.json()["items"][0]
    assert row["delay"]["late"] is True
    assert row["delay"]["slowest"] == "to_app"
    assert "caught_from_inbox" in row["delay"]["stages"][1]["reasons"]


# --- A warning for each late SMS ------------------------------------------


async def _late_alerts(
    app: Any,
    delivery: dict[str, Any] | None,
    client: AsyncClient,
    auth: dict[str, str],
    name: str,
) -> list[dict[str, Any]]:
    from relay.infrastructure.alerts import current_alerts

    _, bundle = await provision(client, auth, name)
    now = datetime.now(UTC)
    item = event(bundle["installation_id"])
    item["occurred_at"] = (now - timedelta(minutes=50)).isoformat()
    if delivery is not None:
        item["delivery"] = delivery
    await client.post(BATCH, headers=headers(bundle), json={"events": [item]})
    async with app.state.database.session() as session:
        alerts = await current_alerts(session, app.state.settings)
    return [alert for alert in alerts if alert["kind"] == "late_sms"]


@pytest.mark.asyncio
async def test_late_sms_warning_with_confirmed_fix(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    from relay.infrastructure.alerts import describe

    now = datetime.now(UTC)
    [alert] = await _late_alerts(
        app,
        {
            "source": "inbox",
            "phone_received_at": (now - timedelta(minutes=50)).isoformat(),
            "capture": {"unrestricted": False, "screen_on": False},
            "sent_at": now.isoformat(),
        },
        client,
        auth_headers,
        "late-fix",
    )
    assert alert["stage"] == "to_app"
    assert [fix["cause"] for fix in alert["fixes"]] == ["battery_optimized"]
    line = describe(alert, ZoneInfo("Africa/Cairo"))
    assert "50 min" in line and "Unrestricted" in line


@pytest.mark.asyncio
async def test_late_sms_reaching_phone_late_has_no_fix(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    """Battery optimisation was on, but the SMS reached the phone late: the
    battery setting is not the confirmed cause, so no advice."""
    now = datetime.now(UTC)
    [alert] = await _late_alerts(
        app,
        {
            "source": "live",
            "phone_received_at": now.isoformat(),
            "capture": {"unrestricted": False},
            "sent_at": now.isoformat(),
        },
        client,
        auth_headers,
        "late-carrier",
    )
    assert alert["stage"] == "to_phone"
    assert alert["fixes"] == []


@pytest.mark.asyncio
async def test_fast_sms_no_warning(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    from relay.infrastructure.alerts import current_alerts

    _, bundle = await provision(client, auth_headers, "late-none")
    await client.post(
        BATCH,
        headers=headers(bundle),
        json={"events": [event(bundle["installation_id"])]},
    )
    async with app.state.database.session() as session:
        alerts = await current_alerts(session, app.state.settings)
    assert [a for a in alerts if a["kind"] == "late_sms"] == []


def test_late_sms_in_warnings_email() -> None:
    from relay.infrastructure.alerts import render_email

    alert = {
        "key": "late_sms:x",
        "kind": "late_sms",
        "device": "Bank phone",
        "since": T0.isoformat(),
        "minutes": 170,
        "stage": "to_app",
        "reasons": ["caught_from_inbox"],
        "fixes": [{"cause": "battery_optimized", "en": "Set Unrestricted.", "ar": "-"}],
    }
    html = render_email([alert], ZoneInfo("Africa/Cairo"), T0)
    assert (
        "arrived late" in html and "2 h 50 min" in html and "Set Unrestricted." in html
    )


@pytest.mark.asyncio
async def test_setting_seen_only_at_send_is_no_proof_for_a_late_catch(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    """The SMS waited before the app caught it; battery saver is only known
    to be on when it was finally sent: no advice."""
    now = datetime.now(UTC)
    [alert] = await _late_alerts(
        app,
        {
            "source": "inbox",
            "phone_received_at": (now - timedelta(minutes=50)).isoformat(),
            "send": {"power_save": True},
            "sent_at": now.isoformat(),
        },
        client,
        auth_headers,
        "late-send-only",
    )
    assert alert["stage"] == "to_app"
    assert alert["fixes"] == []


def test_trimmed_attempts_do_not_claim_the_upload_was_held_back() -> None:
    """Only the last five attempts reach the server: the first of those is
    not the first try, so nothing says Android held the upload back."""
    attempts = [{"at": iso(10 + i), "result": "timeout"} for i in range(5)]
    result = explain(
        at(0),
        at(0.1),
        at(30),
        {
            "queued_at": iso(0.1),
            "attempts": attempts,
            "attempt_count": 9,
            "sent_at": iso(30),
        },
    )
    assert "upload_job_deferred" not in stage(result, "to_send")["reasons"]
