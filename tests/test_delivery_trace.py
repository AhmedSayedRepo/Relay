"""The delivery record a bank SMS phone sends beside each SMS: when each stage
happened and the phone's state, kept with the event; a broken one never costs
the SMS."""

from datetime import UTC, datetime, timedelta
from typing import Any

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
