"""Why a receipt phone went quiet, from the health report its app sends
with each heartbeat (app 0.8.1 and later).

Two kinds of answer:
- why the last silence happened, worked out when the phone checks in again
  after more than an hour (phone off, app closed by Android, no internet);
- what still puts the phone at risk now (battery saving holds the app
  back, the photo folder can no longer be read, battery nearly empty).

Codes, not sentences: the portal shows them in English or Arabic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

GAP = timedelta(hours=1)  # same as alerts.QUIET
CRASH_SHOWN = timedelta(hours=24)  # how long a crash report stays on view
# Android's reasons for closing the app, as the phone names them.
KILLED = {
    "low_memory",
    "battery_saving",
    "frozen",
    "system",
    "crash",
    "crash_native",
    "anr",  # not responding (1.0.2+; older apps say "crash")
}
STOPPED = {"force_stopped", "user_stopped"}


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def gap_reason(
    report: dict[str, Any],
    previous: datetime | None,
    now: datetime,
    threshold: timedelta = GAP,
) -> dict[str, Any] | None:
    """Why the phone was silent from ``previous`` to ``now``; None when it
    was not silent for long. ``reason`` is one of phone_off, force_stopped,
    app_killed (with ``detail``: Android's reason), no_internet."""
    if previous is None or now - previous < threshold:
        return None
    base = {"from": previous.isoformat(), "to": now.isoformat()}
    boot = _time(report.get("boot_at"))
    if boot is not None and previous < boot <= now:
        return base | {"reason": "phone_off", "at": boot.isoformat()}
    exits = report.get("exits")
    for item in exits if isinstance(exits, list) else []:
        at = _time(item.get("at")) if isinstance(item, dict) else None
        if at is None or not previous <= at <= now:
            continue
        reason = str(item.get("reason"))
        if reason in STOPPED:
            return base | {"reason": "force_stopped", "at": at.isoformat()}
        if reason in KILLED:
            return base | {
                "reason": "app_killed",
                "detail": reason,
                "at": at.isoformat(),
            }
    # The app kept running and the phone stayed on: it could not reach Relay.
    return base | {"reason": "no_internet"}


def risks(report: dict[str, Any] | None) -> list[str]:
    """What may make the phone go quiet again, most serious first."""
    if not isinstance(report, dict):
        return []
    found: list[str] = []
    if report.get("sms_allowed") is False:
        found.append("sms_denied")
    if report.get("instapay_allowed") is False:
        found.append("instapay_off")
    elif report.get("instapay_connected") is False:
        found.append("instapay_disconnected")
    if report.get("folders_ok") is False:
        found.append("folder_lost")
    # An app set to Unrestricted is exempt from Android's standby buckets: a
    # "rare" bucket (an app not opened often) alone is not a restriction.
    unrestricted = report.get("battery_unrestricted") is True
    if (
        report.get("battery_unrestricted") is False
        or report.get("background_restricted") is True
        or (report.get("standby_bucket") == "restricted" and not unrestricted)
    ):
        found.append("battery_restricted")
    percent = report.get("battery_percent")
    if isinstance(percent, int) and percent <= 15 and report.get("charging") is False:
        found.append("battery_low")
    if report.get("power_save") is True:
        found.append("power_save")
    return found


def stored(
    report: dict[str, Any], previous_seen: datetime | None, now: datetime, old: Any
) -> dict[str, Any]:
    """What to keep on the device: the latest report, and the last silence
    explained (kept until a newer silence replaces it)."""
    kept = {key: value for key, value in report.items() if key != "gap"}
    # Silence is measured from the last report, not the last contact: the
    # first request after a silence (a configuration check) moves last_seen
    # before the report arrives, and the silence went unseen (10 Dec).
    last_report = _time(old.get("heartbeat_at")) if isinstance(old, dict) else None
    if last_report is not None and (
        previous_seen is None or last_report < previous_seen
    ):
        previous_seen = last_report
    kept["heartbeat_at"] = now.isoformat()
    gap = gap_reason(report, previous_seen, now)
    if gap is None and isinstance(old, dict) and isinstance(old.get("gap"), dict):
        gap = old["gap"]
    if gap is not None:
        kept["gap"] = gap
    return kept


def current_crash(health: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """The last crash, while it still matters: hidden once the app was
    updated after it (the update may hold the fix) or after a day."""
    crash = health.get("last_crash")
    if not isinstance(crash, dict):
        return None
    at = _time(crash.get("at"))
    if at is None or now - at > CRASH_SHOWN:
        return None
    exits = health.get("exits")
    for item in exits if isinstance(exits, list) else []:
        if not isinstance(item, dict) or item.get("reason") != "updated":
            continue
        updated = _time(item.get("at"))
        if updated is not None and updated > at:
            return None
    return crash


def summary(health: Any, now: datetime | None = None) -> dict[str, Any] | None:
    """For the portal and emails: the last silence and current risks."""
    if not isinstance(health, dict):
        return None
    gap = health.get("gap")
    return {
        "gap": gap if isinstance(gap, dict) else None,
        "last_crash": current_crash(health, now or datetime.now(UTC)),
        "risks": risks(health),
        "battery_percent": health.get("battery_percent"),
        "charging": health.get("charging"),
        "reported_at": health.get("reported_at"),
    }


WORDS = {
    "phone_off": "the phone was off or restarted",
    "force_stopped": "the app was force-stopped on the phone",
    "app_killed": "Android closed the app",
    "no_internet": "the phone had no internet (or was in deep sleep)",
    "sms_denied": "the app is no longer allowed to receive SMS",
    "instapay_off": "the app can no longer read InstaPay notifications",
    "instapay_disconnected": "the InstaPay notification reader is not connected",
    "folder_lost": "the app can no longer read the photo folder",
    "battery_restricted": "battery saving limits the app",
    "battery_low": "the battery is almost empty",
    "power_save": "the phone is in power saving mode",
}


def describe(info: Any) -> str:
    """One English phrase for emails from ``summary``: the last silence,
    then risks."""
    if not isinstance(info, dict):
        return "no health report yet (app older than 0.8.1)"
    parts = []
    if info["gap"]:
        parts.append(
            "last time " + WORDS.get(str(info["gap"].get("reason")), "unknown")
        )
    parts += [WORDS[code] for code in info.get("risks") or [] if code in WORDS]
    crash = info.get("last_crash")
    if isinstance(crash, dict) and crash.get("error"):
        parts.append(f"last crash {crash.get('at', '')}: {crash['error']}")
    return "; ".join(parts) or "no problem reported"
