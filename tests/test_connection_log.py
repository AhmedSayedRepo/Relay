from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from relay.domain.phone_fixes import confirmed_fixes
from relay.infrastructure.connection_log import (
    PHONE_THRESHOLD,
    SMS_THRESHOLD,
    connection_gaps,
    working_part,
)
from relay.infrastructure.phone_health import gap_reason

CAIRO = ZoneInfo("Africa/Cairo")


def at(hour: int, minute: int = 0, day: int = 18) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=CAIRO)


DAY = (at(0), at(0, day=19))
NOW = at(16, 30)


def regular() -> list[tuple[datetime, dict | None]]:
    times = [at(9) + timedelta(minutes=15 * i) for i in range(11)]  # to 11:30
    times += [at(15, 34) + timedelta(minutes=15 * i) for i in range(4)]
    return [(moment, None) for moment in times]


def with_report(report: dict) -> list[tuple[datetime, dict | None]]:
    return [(m, report if m == at(15, 34) else r) for m, r in regular()]


# A report that can tell "the phone was on and the app kept running": it has
# a boot time and the app's exit list (Android 11+).
COMPLETE = {"boot_at": at(8).isoformat(), "exits": []}


def run(contacts, sms_phone=True, threshold=SMS_THRESHOLD, window=DAY, now=NOW):
    return connection_gaps(contacts, *window, threshold, sms_phone, now)


def test_one_gap_without_report_is_unknown() -> None:
    (gap,) = run(regular())
    assert (gap.start, gap.end, gap.open) == (at(11, 30), at(15, 34), False)
    assert gap.cause == "unknown" and gap.fixes == ()


def test_app_killed_with_battery_fix() -> None:
    report = {
        "exits": [{"at": at(13).isoformat(), "reason": "battery_saving"}],
        "battery_unrestricted": False,
    }
    (gap,) = run(with_report(report))
    assert (gap.cause, gap.detail) == ("app_killed", "battery_saving")
    assert [f.cause for f in gap.fixes] == ["battery_optimized"]


def test_no_internet_has_no_battery_fix() -> None:
    (gap,) = run(with_report(COMPLETE | {"battery_unrestricted": False}))
    assert gap.cause == "no_internet" and gap.fixes == ()


def test_sms_permission_fix_with_any_cause() -> None:
    report = COMPLETE | {"battery_unrestricted": False, "sms_allowed": False}
    (gap,) = run(with_report(report))
    assert gap.cause == "no_internet"
    assert [f.cause for f in gap.fixes] == ["sms_permission_off"]


def test_no_fix_for_a_non_sms_phone() -> None:
    report = {
        "exits": [{"at": at(13).isoformat(), "reason": "battery_saving"}],
        "battery_unrestricted": False,
    }
    (gap,) = run(with_report(report), sms_phone=False, threshold=PHONE_THRESHOLD)
    assert gap.cause == "app_killed" and gap.fixes == ()
    assert confirmed_fixes(report)  # the report alone would have offered one


def test_report_after_window_is_unknown() -> None:
    late = at(15, 34) + timedelta(minutes=21)
    contacts = [(m, None) for m, _ in regular() if m < at(15, 34)]
    contacts += [(at(15, 34), None), (late, {"battery_unrestricted": False})]
    (gap,) = run(contacts, now=at(16, 10))
    assert gap.cause == "unknown"


def test_same_second_contacts_make_no_gap() -> None:
    contacts = [
        (at(9), None),
        (at(9, 10), None),
        (at(9, 10), {"battery_percent": 50}),
        (at(9, 20), None),
    ]
    assert run(contacts, window=(at(9), at(9, 21)), now=at(9, 21)) == []


def test_no_contacts_is_one_open_gap() -> None:
    (gap,) = run([], now=at(12))
    assert (gap.start, gap.end, gap.open, gap.cause) == (at(0), at(12), True, "unknown")


def test_open_gap_from_last_contact_before_the_day() -> None:
    (gap,) = run([(at(20, day=17), None)], now=at(12))
    assert (gap.start, gap.end, gap.open) == (at(20, day=17), at(12), True)


def test_gap_crossing_midnight_in_both_windows() -> None:
    contacts = [(at(22, 30, day=17), None), (at(23, day=17), None), (at(1), None)]
    contacts += [(at(1, 15), None)]
    expected = (at(23, day=17), at(1))
    (today,) = run(contacts, now=at(1, 40))
    assert (today.start, today.end) == expected
    window = (at(0, day=17), at(0))
    (yesterday,) = run(
        contacts, threshold=PHONE_THRESHOLD, window=window, now=at(1, 40)
    )
    assert (yesterday.start, yesterday.end) == expected


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (at(23, 30, 17), at(9, 40), (at(9), at(9, 40))),
        (at(23, 30, 17), at(9, 10), (at(9), at(9, 10))),
        (at(2), at(5), None),
    ],
)
def test_working_part(start, end, expected) -> None:
    (gap,) = connection_gaps(
        [(start, None), (end, None)],
        start - timedelta(hours=1),
        end,
        SMS_THRESHOLD,
        True,
        at(23),
    )
    assert working_part(gap, CAIRO) == expected


def test_gap_reason_threshold() -> None:
    previous = datetime(2026, 12, 18, 10, tzinfo=UTC)
    now = previous + timedelta(minutes=40)
    assert gap_reason({}, previous, now) is None
    found = gap_reason({}, previous, now, threshold=timedelta(minutes=30))
    assert found is not None and found["reason"] == "no_internet"


def test_a_past_days_gap_ends_at_its_real_contact_not_the_day_end() -> None:
    contacts = [(at(22, 50), None), (at(23), None), (at(7, day=19), None)]
    contacts += [(at(7, 10, day=19), None)]
    (gap,) = run(contacts, now=at(12, day=19))
    assert (gap.start, gap.end, gap.open) == (at(23), at(7, day=19), False)


def test_a_gap_is_open_only_when_it_reaches_now() -> None:
    # Nothing after the last contact: still going on, up to now (unclipped).
    (gap,) = run([(at(22, 50), None), (at(23), None)], now=at(12, day=20))
    assert (gap.start, gap.end, gap.open) == (at(23), at(12, day=20), True)


@pytest.mark.parametrize(
    "report",
    [
        {"battery_unrestricted": False},
        {"boot_at": at(8).isoformat()},
        {"exits": []},
    ],
)
def test_no_internet_is_only_claimed_when_the_report_can_show_it(report) -> None:
    (gap,) = run(with_report(report))
    assert gap.cause == "unknown" and gap.detail is None and gap.fixes == ()


def test_a_report_without_exits_still_gives_a_confirmed_permission_fix() -> None:
    report = {"battery_unrestricted": False, "sms_allowed": False}
    (gap,) = run(with_report(report))
    assert gap.cause == "unknown"
    assert [f.cause for f in gap.fixes] == ["sms_permission_off"]


def test_working_part_covers_every_day_the_gap_touches() -> None:
    # 20:00 to 08:00 the next morning: only the evening is inside working hours.
    start, end = at(20, 0, 17), at(8, 0, 18)
    gap = connection_gaps(
        [(start, None), (end, None)],
        at(0, 0, 17),
        at(0, 0, 19),
        SMS_THRESHOLD,
        True,
        at(23, 0, 18),
    )[0]
    assert working_part(gap, CAIRO) == (start, at(23, 0, 17))


def test_working_part_spans_first_to_last_qualifying_day() -> None:
    start, end = at(22, 0, 16), at(10, 0, 18)
    gap = connection_gaps(
        [(start, None), (end, None)],
        at(0, 0, 16),
        at(0, 0, 19),
        SMS_THRESHOLD,
        True,
        at(23, 0, 18),
    )[0]
    assert working_part(gap, CAIRO) == (at(22, 0, 16), at(10, 0, 18))


def test_working_part_ignores_a_day_part_below_the_minimum() -> None:
    start, end = at(22, 30, 17), at(9, 40, 18)  # 30 min the evening, 40 the morning
    gap = connection_gaps(
        [(start, None), (end, None)],
        at(0, 0, 17),
        at(0, 0, 19),
        SMS_THRESHOLD,
        True,
        at(23, 0, 18),
    )[0]
    minimum = timedelta(minutes=35)
    assert working_part(gap, CAIRO, minimum=minimum) == (at(9, 0, 18), end)
