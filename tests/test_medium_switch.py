"""PP-OCRv6 medium is off in reading again unless RELAY_V6_MEDIUM=1."""

import pytest

from relay.infrastructure import ppocr_reader


def test_medium_is_off_unless_switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ppocr_reader, "strong_engine", lambda name: object())
    monkeypatch.delenv("RELAY_V6_MEDIUM", raising=False)
    assert ppocr_reader.strong_readers() == []
    monkeypatch.setenv("RELAY_V6_MEDIUM", "1")
    assert [name for name, _ in ppocr_reader.strong_readers()] == ["medium"]
