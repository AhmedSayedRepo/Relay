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
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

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


# --- Explaining a delay ---------------------------------------------------

# A stage longer than this is a delay worth explaining.
SLOW = timedelta(seconds=120)


@dataclass(frozen=True, slots=True)
class Stage:
    name: str  # to_phone, to_app, to_send, to_server
    started: datetime
    ended: datetime
    reasons: list[str]

    @property
    def seconds(self) -> int:
        return max(0, int((self.ended - self.started).total_seconds()))


def _at(value: JsonValue) -> datetime | None:
    text = utc_time(value)
    return datetime.fromisoformat(text) if text else None


def _state(value: JsonValue) -> dict[str, JsonValue]:
    return value if isinstance(value, dict) else {}


def _records(value: JsonValue) -> list[dict[str, JsonValue]]:
    return (
        [item for item in value if isinstance(item, dict)]
        if isinstance(value, list)
        else []
    )


def state_reasons(state: dict[str, JsonValue]) -> list[str]:
    """What in the phone's state held the app back at that moment. The
    settings causes share their names with ``phone_fixes``."""
    reasons = []
    if state.get("idle") is True:
        reasons.append("doze")
    elif state.get("light_idle") is True:
        reasons.append("light_doze")
    if state.get("unrestricted") is False:
        reasons.append("battery_optimized")
    if state.get("background_restricted") is True:
        reasons.append("background_restricted")
    if state.get("power_save") is True:
        reasons.append("battery_saver_on")
    if state.get("bucket") == "restricted":
        reasons.append("standby_restricted")
    elif state.get("bucket") == "rare":
        reasons.append("standby_rare")
    if state.get("network") == "none":
        reasons.append("no_network")
    elif state.get("validated") is False:
        reasons.append("network_without_internet")
    return reasons


def _to_phone(
    center: datetime, phone: datetime, capture: dict[str, JsonValue]
) -> Stage:
    reasons = []
    if phone - center > SLOW:
        boot = _at(capture.get("boot_at"))
        off = boot is not None and center <= boot <= phone
        reasons.append("phone_was_off" if off else "carrier_or_no_signal")
    return Stage("to_phone", center, phone, reasons)


def _to_app(start: datetime, captured: datetime, record: dict[str, JsonValue]) -> Stage:
    if captured - start <= SLOW:
        return Stage("to_app", start, captured, [])
    if not record:
        return Stage("to_app", start, captured, ["no_delivery_record"])
    capture = _state(record.get("capture"))
    source = record.get("source")
    reasons = []
    if source == "inbox":
        reasons.append("caught_from_inbox")
        started = _at(capture.get("app_started_at"))
        if started is not None and started > start:
            reasons.append("app_was_not_running")
        for item in _records(record.get("exits")):
            if isinstance(item.get("reason"), str):
                reasons.append(f"app_closed_{item['reason']}")
        if isinstance(record.get("trigger"), str):
            reasons.append(f"caught_at_{record['trigger']}")
    elif source == "notification":
        reasons.append("notification_shown_late")
    else:
        reasons.append("app_slow_to_save")
    return Stage("to_app", start, captured, reasons + state_reasons(capture))


def _to_send(captured: datetime, end: datetime, record: dict[str, JsonValue]) -> Stage:
    if end - captured <= SLOW:
        return Stage("to_send", captured, end, [])
    if not record:
        return Stage("to_send", captured, end, ["no_delivery_record"])
    attempts = _records(record.get("attempts"))
    count = record.get("attempt_count")
    failed = count - 1 if type(count) is int and count > 0 else len(attempts)
    reasons = [f"failed_attempts_{failed}"] if failed > 0 else []
    for item in attempts:
        if isinstance(item.get("result"), str) and item["result"] != "auth_renewed":
            reasons.append(f"upload_{item['result']}")
    # The first try is known only when no attempt was trimmed on the phone.
    whole = type(count) is int and count - 1 == len(attempts)
    first = (
        _at(attempts[0].get("at") if attempts else record.get("sent_at"))
        if whole or not attempts
        else None
    )
    begun = _at(record.get("queued_at")) or captured
    if first is not None and first - begun > SLOW:
        # Android held the upload job back: Doze, standby or no network.
        reasons.append("upload_job_deferred")
    reasons += state_reasons(_state(record.get("capture")))
    reasons += [f"{r}_at_send" for r in state_reasons(_state(record.get("send")))]
    return Stage("to_send", captured, end, reasons)


def explain(
    occurred_at: datetime,
    captured_at: datetime,
    received_at: datetime,
    delivery: JsonValue,
) -> dict[str, JsonValue]:
    """Each stage of one SMS with its length and why a slow one was slow.

    to_phone: the bank's SMS centre to the phone; to_app: the phone to the
    app; to_send: the app to the request that got through; to_server: that
    request to the server. An event from before the delivery record still
    splits into to_app and to_send from captured_at."""
    record = delivery if isinstance(delivery, dict) else {}
    center = _at(record.get("sms_center_at")) or occurred_at
    phone = _at(record.get("phone_received_at"))
    sent = _at(record.get("sent_at"))
    stages = []
    if phone is not None:
        stages.append(_to_phone(center, phone, _state(record.get("capture"))))
    stages.append(_to_app(phone or center, captured_at, record))
    stages.append(_to_send(captured_at, sent or received_at, record))
    if sent is not None:
        slow = received_at - sent > SLOW
        reasons = ["slow_request_or_phone_clock"] if slow else []
        stages.append(Stage("to_server", sent, received_at, reasons))
    total = max(0, int((received_at - center).total_seconds()))
    slowest = max(stages, key=lambda item: item.seconds)
    source = record.get("source")
    return {
        "total_seconds": total,
        "late": total > SLOW.total_seconds(),
        "slowest": slowest.name if slowest.seconds > SLOW.total_seconds() else None,
        "source": source if isinstance(source, str) else None,
        "stages": [
            {
                "stage": item.name,
                "from": item.started.isoformat(),
                "to": item.ended.isoformat(),
                "seconds": item.seconds,
                "reasons": list(dict.fromkeys(item.reasons)),
            }
            for item in stages
        ],
    }
