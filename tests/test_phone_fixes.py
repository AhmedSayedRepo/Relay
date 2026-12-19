"""A fix is offered only when the phone's own report confirms the cause."""

import pytest

from relay.domain.phone_fixes import confirmed_fixes


def causes(state: dict[str, object]) -> list[str]:
    return [fix.cause for fix in confirmed_fixes(state)]


@pytest.mark.parametrize(
    ("state", "cause"),
    [
        ({"battery_unrestricted": False}, "battery_optimized"),
        ({"unrestricted": False}, "battery_optimized"),
        ({"background_restricted": True}, "background_restricted"),
        ({"power_save": True}, "battery_saver_on"),
        ({"standby_bucket": "restricted"}, "standby_restricted"),
        ({"bucket": "restricted"}, "standby_restricted"),
        ({"sms_allowed": False}, "sms_permission_off"),
        ({"instapay_allowed": False}, "notification_access_off"),
    ],
)
def test_each_confirmed_cause_has_its_fix(state: dict[str, object], cause: str) -> None:
    fixes = confirmed_fixes(state)
    assert [fix.cause for fix in fixes] == [cause]
    assert fixes[0].en and fixes[0].ar


@pytest.mark.parametrize(
    "state",
    [
        {},
        {"battery_unrestricted": True, "background_restricted": False},
        {"power_save": False, "standby_bucket": "rare", "idle": True},
        {"battery_unrestricted": "false", "sms_allowed": None},
    ],
)
def test_no_confirmed_cause_no_advice(state: dict[str, object]) -> None:
    assert confirmed_fixes(state) == []


def test_same_cause_from_both_keys_once() -> None:
    assert causes({"unrestricted": False, "battery_unrestricted": False}) == [
        "battery_optimized"
    ]
