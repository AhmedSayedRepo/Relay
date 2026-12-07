"""A person confirming a receipt checks its amount only: currency defaults to
EGP, and a reference, date or time left out no longer blocks it."""

from typing import Any

from relay.domain.review_trust import unresolved_required_fields


def _field(trust: str, value: str | None, reason: str) -> dict[str, Any]:
    return {"trust": trust, "value": value, "reason": reason}


def _metadata(**fields: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 2, "fields": fields}


REVIEWED = "OPERATOR_CONFIRMED"
LEFT_OUT = ("REVIEW_REQUIRED", None, "operator_unavailable")


def test_left_out_reference_date_and_time_do_not_block() -> None:
    metadata = _metadata(
        amount=_field(REVIEWED, "2160.00", "operator_confirmed"),
        currency=_field("OPERATOR_CORRECTED", "EGP", "operator_corrected"),
        reference_number=_field(*LEFT_OUT),
        date=_field(*LEFT_OUT),
        time=_field(*LEFT_OUT),
    )
    assert unresolved_required_fields(metadata) == []


def test_amount_and_currency_still_block_when_left_out() -> None:
    metadata = _metadata(
        amount=_field(*LEFT_OUT),
        currency=_field(*LEFT_OUT),
        reference_number=_field(*LEFT_OUT),
        date=_field(*LEFT_OUT),
        time=_field(*LEFT_OUT),
    )
    assert unresolved_required_fields(metadata) == ["amount", "currency"]


def test_unread_reference_still_blocks_until_left_out() -> None:
    metadata = _metadata(
        amount=_field(REVIEWED, "2160.00", "operator_confirmed"),
        currency=_field(REVIEWED, "EGP", "operator_confirmed"),
    )
    assert unresolved_required_fields(metadata) == ["reference_number", "date", "time"]
