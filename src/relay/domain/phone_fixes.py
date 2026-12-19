"""What to change on a phone, offered only when the phone's own report
confirms the cause.

A warning about a late bank SMS or a silent phone carries a fix only when a
logged flag proves it: battery optimisation on, background use blocked,
battery saver on, Android's restricted standby group, a permission off. A
missing or unknown flag gives no fix, and there is never a list of things to
try. Reads both the heartbeat's health report and the per-SMS delivery
record (``domain.delivery``), whose names differ for the same facts.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class PhoneFix:
    cause: str
    en: str
    ar: str


_FIXES = {
    "battery_optimized": PhoneFix(
        "battery_optimized",
        "Battery optimisation was on for Relay Bank SMS. On the phone: App info "
        "> Battery > Unrestricted.",
        "توفير البطارية كان شغال على Relay Bank SMS. من الموبايل: معلومات "
        "التطبيق > البطارية > غير مقيد.",
    ),
    "background_restricted": PhoneFix(
        "background_restricted",
        "Android was blocking Relay Bank SMS in the background. On the phone: "
        "App info > Battery > allow background usage.",
        "أندرويد كان مانع Relay Bank SMS يشتغل في الخلفية. من الموبايل: معلومات "
        "التطبيق > البطارية > السماح بالاستخدام في الخلفية.",
    ),
    "battery_saver_on": PhoneFix(
        "battery_saver_on",
        "Battery saver was on. Turn it off on the phone (Settings > Battery).",
        "وضع توفير الطاقة كان شغال. اقفله من الموبايل (الإعدادات > البطارية).",
    ),
    "standby_restricted": PhoneFix(
        "standby_restricted",
        "Android had put Relay Bank SMS in its restricted group. Open the app "
        "once and set App info > Battery > Unrestricted.",
        "أندرويد كان حاطط Relay Bank SMS في المجموعة المقيدة. افتح التطبيق مرة "
        "وخلي معلومات التطبيق > البطارية > غير مقيد.",
    ),
    "sms_permission_off": PhoneFix(
        "sms_permission_off",
        "Relay Bank SMS may not receive SMS. On the phone: App info > "
        "Permissions > SMS > Allow.",
        "Relay Bank SMS مش مسموحله يستقبل الرسايل. من الموبايل: معلومات "
        "التطبيق > الأذونات > الرسائل > سماح.",
    ),
    "notification_access_off": PhoneFix(
        "notification_access_off",
        "Relay Bank SMS may not read notifications. On the phone: Settings > "
        "Apps > Special access > Notification access > Relay Bank SMS.",
        "Relay Bank SMS مش مسموحله يقرا الإشعارات. من الموبايل: الإعدادات > "
        "التطبيقات > وصول خاص > الوصول للإشعارات > Relay Bank SMS.",
    ),
}


def _is(state: Mapping[str, Any], keys: tuple[str, ...], value: object) -> bool:
    """Whether any of the names for one fact holds exactly this value."""
    return any(
        type(state.get(key)) is type(value) and state.get(key) == value for key in keys
    )


def confirmed_fixes(state: Mapping[str, Any]) -> list[PhoneFix]:
    """The fixes the report proves are needed, in the order to apply them."""
    found = []
    if _is(state, ("battery_unrestricted", "unrestricted"), False):
        found.append("battery_optimized")
    if _is(state, ("background_restricted",), True):
        found.append("background_restricted")
    if _is(state, ("power_save",), True):
        found.append("battery_saver_on")
    if _is(state, ("standby_bucket", "bucket"), "restricted"):
        found.append("standby_restricted")
    if _is(state, ("sms_allowed",), False):
        found.append("sms_permission_off")
    if _is(state, ("instapay_allowed",), False):
        found.append("notification_access_off")
    return [_FIXES[cause] for cause in found]
