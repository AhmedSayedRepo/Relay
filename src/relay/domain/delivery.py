"""When each stage of a bank SMS happened on its way to Relay, and why a stage
took long.

The bank SMS phone sends, beside each SMS, a small delivery record: when the
bank's SMS centre stamped it, when the phone received it, how the app caught
it (live, later from the inbox, or from a notification), the phone's state
then (screen, network, Doze, standby bucket, battery saving), every upload
attempt that failed and why, and when the request that got through left the
phone. Only times, flags and Android's own names: no message content.

The record is diagnostic: a broken or unknown one is dropped, never the SMS.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime

from relay.domain.agent import JsonValue

MAX_DELIVERY_BYTES = 3072
MAX_ATTEMPTS = 8
MAX_EXITS = 5

SOURCES = {"live", "inbox", "notification"}
TRIGGERS = {"receiver", "listener", "sync", "upload", "app_start", "manual"}
NETWORKS = {"none", "wifi", "cellular", "ethernet", "vpn", "other"}
BUCKETS = {"active", "working_set", "frequent", "rare", "restricted", "other"}
# PhoneHealthReader.exitReason on the phone.
EXIT_REASONS = {
    "exit_self",
    "system",
    "low_memory",
    "crash",
    "crash_native",
    "anr",
    "battery_saving",
    "force_stopped",
    "user_stopped",
    "frozen",
    "updated",
    "other",
}
ATTEMPT_RESULTS = {
    "no_network",
    "network_error",
    "timeout",
    "rate_limited",
    "server_error",
    "auth_renewed",
    "refused_trace",
    "other",
}
TIMES = (
    "sms_center_at",
    "phone_received_at",
    "last_inbox_check_at",
    "queued_at",
    "sent_at",
)
_FLAGS = (
    "screen_on",
    "idle",
    "light_idle",
    "power_save",
    "unrestricted",
    "background_restricted",
    "validated",
    "metered",
    "charging",
)


def utc_time(value: JsonValue) -> str | None:
    """An ISO time with a zone, as UTC; anything else is None."""
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(UTC).isoformat()
    except OverflowError:
        return None


def _word(value: JsonValue, allowed: set[str]) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


def _number(value: JsonValue, top: int) -> int | None:
    return value if type(value) is int and 0 <= value <= top else None


def phone_state(raw: JsonValue) -> dict[str, JsonValue] | None:
    """The phone's state at one moment: known flags, times and names."""
    if not isinstance(raw, dict):
        return None
    found: dict[str, JsonValue] = {
        key: raw[key] for key in _FLAGS if type(raw.get(key)) is bool
    }
    for key in ("app_started_at", "boot_at"):
        if (at := utc_time(raw.get(key))) is not None:
            found[key] = at
    if (network := _word(raw.get("network"), NETWORKS)) is not None:
        found["network"] = network
    if (bucket := _word(raw.get("bucket"), BUCKETS)) is not None:
        found["bucket"] = bucket
    if (battery := _number(raw.get("battery"), 100)) is not None:
        found["battery"] = battery
    return found or None


def _attempt(raw: JsonValue) -> dict[str, JsonValue] | None:
    if not isinstance(raw, dict):
        return None
    at, result = utc_time(raw.get("at")), _word(raw.get("result"), ATTEMPT_RESULTS)
    if at is None or result is None:
        return None
    found: dict[str, JsonValue] = {"at": at, "result": result}
    status = raw.get("status")
    if type(status) is int and 100 <= status <= 599:
        found["status"] = status
    if (state := phone_state(raw.get("state"))) is not None:
        found["state"] = state
    return found


def _exit(raw: JsonValue) -> dict[str, JsonValue] | None:
    if not isinstance(raw, dict):
        return None
    at, reason = utc_time(raw.get("at")), _word(raw.get("reason"), EXIT_REASONS)
    return {"at": at, "reason": reason} if at and reason else None


def _kept(
    raw: JsonValue,
    limit: int,
    keep: Callable[[JsonValue], dict[str, JsonValue] | None],
) -> list[JsonValue]:
    if not isinstance(raw, list):
        return []
    return [item for item in map(keep, raw[:limit]) if item is not None]


def parse_delivery(raw: JsonValue) -> dict[str, JsonValue] | None:
    """The delivery record as stored (known keys and values only), or None."""
    if not isinstance(raw, dict):
        return None
    try:
        size = len(json.dumps(raw, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        return None
    if size > MAX_DELIVERY_BYTES:
        return None
    found: dict[str, JsonValue] = {}
    if (source := _word(raw.get("source"), SOURCES)) is not None:
        found["source"] = source
    if (trigger := _word(raw.get("trigger"), TRIGGERS)) is not None:
        found["trigger"] = trigger
    for key in TIMES:
        if (at := utc_time(raw.get(key))) is not None:
            found[key] = at
    for key in ("capture", "send"):
        if (state := phone_state(raw.get(key))) is not None:
            found[key] = state
    if attempts := _kept(raw.get("attempts"), MAX_ATTEMPTS, _attempt):
        found["attempts"] = attempts
    if (count := _number(raw.get("attempt_count"), 100_000)) is not None:
        found["attempt_count"] = count
    if exits := _kept(raw.get("exits"), MAX_EXITS, _exit):
        found["exits"] = exits
    return found or None
