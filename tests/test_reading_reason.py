"""A photo brought back to Review as unreadable says "still being read" until
Tesseract and PaddleOCR have had their turn; only then "unreadable"."""

from types import SimpleNamespace
from typing import Any

from relay.infrastructure.operations_repository import _status_reason
from relay.infrastructure.text_recheck import VERSION


def _row(machine: dict[str, Any], **resolution: Any) -> SimpleNamespace:
    return SimpleNamespace(
        resolution_result={"unreadable": True} | resolution,
        machine_result=machine,
        hidden_reason=None,
        review_status="NEEDS_REVIEW",
        reviewed_result=None,
        duplicate_of_candidate_id=None,
    )


def test_unreadable_waits_as_reading_until_the_text_readers_have_read_it() -> None:
    read = {VERSION: {"text": "x"}}
    not_yet = _row({})
    waiting_text = _row(read, waiting_for={"reason": "text_reading"})
    waiting_paddle = _row(read, waiting_for={"reason": "paddle_reading"})
    done = _row(read, waiting_for={"reason": "no_amount"})
    assert _status_reason(not_yet, None) == "reading"
    assert _status_reason(waiting_text, None) == "reading"
    assert _status_reason(waiting_paddle, None) == "reading"
    assert _status_reason(done, None) == "unreadable"
