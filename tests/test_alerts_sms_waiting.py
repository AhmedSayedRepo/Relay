"""The bank SMS phone talks to Relay but holds bank SMS it has not sent."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from relay.infrastructure.alerts import _sms_waiting, describe

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _health(queued: int, waited: timedelta, reported: timedelta) -> dict[str, object]:
    return {
        "queued_events": queued,
        "oldest_queued_at": (NOW - reported - waited).isoformat(),
        "heartbeat_at": (NOW - reported).isoformat(),
    }


def test_sms_held_on_the_phone_for_over_ten_minutes_is_a_warning() -> None:
    waiting = _sms_waiting(_health(3, timedelta(minutes=12), timedelta(minutes=2)), NOW)
    assert waiting is not None and waiting[0] == 3
    # Just queued, nothing waiting, an old report, or no report at all: nothing.
    assert (
        _sms_waiting(_health(3, timedelta(minutes=4), timedelta(minutes=2)), NOW)
        is None
    )
    assert (
        _sms_waiting(_health(0, timedelta(hours=1), timedelta(minutes=2)), NOW) is None
    )
    assert (
        _sms_waiting(_health(3, timedelta(hours=1), timedelta(minutes=45)), NOW) is None
    )
    assert _sms_waiting(None, NOW) is None
    assert _sms_waiting({"queued_events": 2}, NOW) is None


def test_the_email_line_says_what_to_do() -> None:
    alert = {
        "kind": "silent_phone",
        "device": "Bank phone",
        "bank": True,
        "waiting": 3,
        "since": (NOW - timedelta(minutes=14)).isoformat(),
    }
    line = describe(alert, ZoneInfo("Africa/Cairo"))
    assert "3 bank SMS waiting on the phone since 13:46" in line
    assert "Open Relay Bank SMS" in line
