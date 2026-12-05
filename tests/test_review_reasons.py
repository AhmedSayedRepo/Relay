"""Which reason a receipt in Review shows: the main one first."""

from types import SimpleNamespace
from typing import Any

from relay.infrastructure.operations_repository import _status_reason
from relay.infrastructure.text_recheck import VERSION


def _row(**resolution: Any) -> SimpleNamespace:
    return SimpleNamespace(
        resolution_result=resolution,
        machine_result={VERSION: {"text": "x"}},
        hidden_reason=None,
        review_status="NEEDS_REVIEW",
        reviewed_result=None,
        duplicate_of_candidate_id=None,
    )


def test_a_read_amount_without_sms_says_so_while_and_after_reading_again() -> None:
    pending = _row(retry_read={"state": "pending", "for": "no_sms"})
    failed = _row(retry_read={"state": "failed", "for": "no_sms"})
    assert _status_reason(pending, None) == "rereading"
    assert _status_reason(failed, None) == "amount_no_sms"


def test_a_rescued_photo_keeps_its_own_reason() -> None:
    rescued = _row(retry_read={"state": "failed", "hidden_as": "not_a_receipt"})
    assert _status_reason(rescued, None) == "unreadable_sms_waiting"


def test_an_unclear_recipient_waits_behind_a_missing_sms() -> None:
    unclear = {"recipient_mismatch": {"kind": "unclear"}}
    no_sms = _row(**unclear, waiting_for={"reason": "no_sms"})
    blocked = _row(**unclear, waiting_for={"reason": "recipient"})
    assert _status_reason(no_sms, None) == "no_sms"
    assert _status_reason(blocked, None) == "recipient_unclear"


def test_a_rejected_photo_sent_to_another_phone_is_not_brought_back() -> None:
    from relay.infrastructure.cli import _sent_elsewhere

    owner = ("YOUSSEF", "01003405232")
    other = {VERSION: {"text": "تم تحويل ٦٢٠ جنيه الي ٠١١٥٣١٢٧٧٣٧"}}
    ours = {VERSION: {"text": "تم تحويل ٦٢٠ جنيه الي ٠١٠٠٣٤٠٥٢٣٢"}}
    assert _sent_elsewhere(other, owner) is True
    assert _sent_elsewhere(ours, owner) is False
    assert _sent_elsewhere(other, None) is False
