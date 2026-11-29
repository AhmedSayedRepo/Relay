"""Search on the list pages: one box plus "search in" (every field, the
amount, the reference, a name, the phone, the person). Arabic-Indic and
Persian digits count as the ASCII ones, so "500" finds "٥٠٠" and back."""

import re
from typing import Literal

SearchField = Literal["all", "amount", "reference", "name", "device", "person"]

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬", "01234567890123456789.,")
_NOT_AMOUNT = re.compile(r"[^0-9.]")


def plain(text: str) -> str:
    """ASCII digits, single spaces."""
    return " ".join(text.translate(_DIGITS).split())


def amount_needle(text: str) -> str:
    """The digits (and decimal point) of what was typed: "1,500 ج.م" -> "1500"."""
    return _NOT_AMOUNT.sub("", plain(text).replace(",", "")).strip(".")


def has_text(value: object, needle: str) -> bool:
    return (
        isinstance(value, str) and plain(needle).casefold() in plain(value).casefold()
    )


def has_amount(value: object, needle: str) -> bool:
    digits = amount_needle(needle)
    if not digits or value is None:
        return False
    return digits in plain(str(value)).replace(",", "")
