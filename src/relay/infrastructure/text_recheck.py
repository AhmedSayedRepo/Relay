"""Plain-text look at every receipt image.

WhatsApp shrinks and recompresses receipt photos, so the layout matcher often
fails on real receipts. Here the whole image is enlarged, sharpened and read
as plain text, to tell receipts from payment requests and other photos, and
to read the sender and recipient for the bank SMS check.
"""

import io
import re
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageOps

from relay.application.processing_errors import ProcessingError
from relay.infrastructure.image_processing import PillowImagePreprocessor

VERSION = "text_recheck_v2"
TARGET_WIDTH = 1600
MAX_SCALE = 3.0
MAX_SIDE = 4000

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_BRAND = re.compile(r"instapay|[اإ]نستا\s*با[يى]|\bIPN\b", re.I)
_SUCCESS = re.compile(
    r"تم\s*التحويل|تمت\s*العملي[ةه]|معامل[ةه]\s*ناجح[ةه]|"
    r"transfer(red)?\s+success|successful\s+trans|"
    r"transaction\s+was\s+successful|approved\s+transaction",
    re.I,
)
_LABEL = re.compile(
    r"المرجع|الرقم\s*المرجعي|مبلغ\s*التحويل|المبلغ\s*المحول|reference|amount", re.I
)
_AMOUNT = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{1,7})(\.\d{1,2})?\s*(?:EGP|جنيه|ج\.م)"
    r"|(?:EGP)\s*(\d{1,3}(?:,\d{3})+|\d{1,7})(\.\d{1,2})?(?![\d.,])",
    re.I,
)
# InstaPay prints a 12-digit reference; bank apps print e.g. "FT26323HQ8RM".
_REFERENCE = re.compile(r"(?<![\dA-Z])(\d{12}|FT[0-9A-Z]{8,14})(?![\dA-Z])")
_REQUEST = re.compile(r"طلب\s*دفع|payment\s*request|request(?:ed)?\s*money|تحصيل", re.I)
# OCR often splits an address ("salma 1594 @instapay"); join up to two parts.
_HANDLE = re.compile(r"([a-z][a-z0-9._-]{1,40}(?:\s\d{1,8})?)\s*@\s*instapay", re.I)
_FAILED = re.compile(
    r"فشل(?:ت)?\s*(?:ال)?(?:معامل[ةه]|عملي[ةه]|تحويل)|"
    r"(?:transaction|transfer)\s+failed|unsuccessful|"
    # A rejected transfer: "عملية مرفوضة", "لقد تجاوزت الحد الشهري للتحويل".
    r"عملي[ةه]\s*مرفوض[ةه]|تم\s*رفض|تجاوزت\s*(?:ال)?حد|"
    r"(?:transaction|transfer)\s+(?:rejected|declined)|limit\s+exceeded|"
    # An error on the send screen: "the phone number or payment address is
    # incorrect, please try again".
    r"غير\s*صحيح|يرجى\s*المحاولة|حاول\s*مر[ةه]\s*[اأ]خرى|try\s+again|incorrect",
    re.I,
)
# Sent but not finished yet: "تم إرسال معاملتك وهي حاليًا قيد التنفيذ".
# InstaPay shows it while the bank settles; the bank SMS follows later.
_PENDING = re.compile(
    r"قيد\s*(?:ال)?تنفيذ|قيد\s*(?:ال)?معالج[ةه]|جار[يى]\s*(?:ال)?تنفيذ|"
    r"(?:transaction|transfer|payment)\s+(?:is\s+)?(?:pending|being\s+processed|in\s+progress)|"
    r"\bpending\b",
    re.I,
)
# What would happen if it failed ("في حال فشل المعاملة، سيتم رد المبلغ"):
# a promise printed on a pending transfer, not a failure.
_IF_FAILED = re.compile(
    r"(?:في\s*حال[ةه]?|عند|لو|إذا|اذا)\s*(?:\S+\s*){0,2}?فشل[^.\n،,]*|"
    r"\b(?:if|in\s+case|should)\b[^.\n]{0,30}\bfail(?:s|ed|ure)?\b[^.\n]*",
    re.I,
)
# The send-money form itself, before anything was sent.
_FORM = re.compile(
    r"[اإ]رسال\s*النقود\s*[اإ]لى|[اأ]ضف\s*سبب\s*التحويل|send\s+money\s+to|"
    r"add\s+(?:a\s+)?reason",
    re.I,
)
_ACCOUNT = re.compile(r"ACCOUNT\s*X+\s*(\d{4})", re.I)
_PHONE = re.compile(r"(?<!\d)(01\d{9})(?!\d)")
MAX_TEXT = 6000
_DATE = re.compile(
    r"\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+20\d\d",
    re.I,
)


_STAMP = re.compile(
    r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+"
    r"(20\d\d)\s+(\d{1,2}):(\d{2})\s*([AP]M)\b",
    re.I,
)
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _stamps(text: str) -> set[tuple[str, str]]:
    """Printed "14 Nov 2026 08:38 PM" stamps as (ISO date, HH:MM:00)."""
    found: set[tuple[str, str]] = set()
    for day, month, year, hour, minute, half in _STAMP.findall(text):
        number, clock = int(day), int(hour)
        if not (1 <= number <= 31 and 1 <= clock <= 12 and int(minute) <= 59):
            continue
        clock = clock % 12 + (12 if half.upper() == "PM" else 0)
        found.add(
            (
                f"{year}-{_MONTHS.index(month.lower()) + 1:02d}-{number:02d}",
                f"{clock:02d}:{minute}:00",
            )
        )
    return found


def enlarge(data: bytes) -> Image.Image:
    """Grayscale, enlarged and sharpened copy for reading small grey text."""
    prepared = PillowImagePreprocessor().preprocess(data)
    image = Image.open(io.BytesIO(prepared.data)).convert("L")
    scale = min(MAX_SCALE, max(1.0, TARGET_WIDTH / max(1, image.width)))
    scale = min(scale, MAX_SIDE / max(image.width, image.height))
    if scale > 1.05:
        size = (round(image.width * scale), round(image.height * scale))
        image = image.resize(size, Image.Resampling.LANCZOS)
    image = ImageOps.autocontrast(image, cutoff=1)
    return image.filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=2))


def _fee_pairs(found: set[str]) -> list[Decimal]:
    """Every total - fee in ``found`` where fee = 0.1% of the amount, at
    least 0.50 and at most 20.00 EGP. The pair checks itself, so a stray
    number cannot pass."""
    values = sorted(Decimal(item) for item in found)
    pairs: list[Decimal] = []
    for total in values:
        for fee in values:
            if fee <= 0 or fee >= total:
                continue
            amount = total - fee
            expected = min(max(amount / 1000, Decimal("0.50")), Decimal("20.00"))
            if abs(expected.quantize(Decimal("0.01")) - fee) <= Decimal("0.01"):
                pairs.append(amount)
    return pairs


def transfer_from_fee(found: set[str]) -> str | None:
    """The transfer amount when the receipt shows InstaPay's fee and total
    (total = amount + fee): the largest whole-pound one, or None."""
    whole = [amount for amount in _fee_pairs(found) if amount == int(amount)]
    return f"{max(whole):.2f}" if whole else None


def transfer_with_piasters(found: set[str]) -> str | None:
    """Like transfer_from_fee for a transfer with piasters (6,686.13 - 6.68 =
    6,679.45). Never the amount read: a misread digit makes such pairs fit
    by chance (4,104.4 - 4.1), so it only counts when a bank SMS of exactly
    this amount waits."""
    cents = [amount for amount in _fee_pairs(found) if amount != int(amount)]
    return f"{max(cents):.2f}" if cents else None


_TOTAL = re.compile(r"[اإ]جمال[يى]|total", re.I)


def transfer_from_total(text: str) -> str | None:
    """When OCR loses the fee: a labelled total with cents is the amount plus
    its 0.1% fee, so the whole-pound amount that fits the fee rule is the
    transfer. Only with a "total" label and a single amount with cents."""
    if not _TOTAL.search(text):
        return None
    with_cents = [Decimal(item) for item in amounts(text) if not item.endswith(".00")]
    if len(with_cents) != 1:
        return None
    total = with_cents[0]
    for amount in range(int(total), max(int(total) - 21, 0), -1):
        found = transfer_from_fee({f"{total:.2f}", f"{total - amount:.2f}"})
        if found is not None:
            return found
    return None


_COLON_CENTS = re.compile(r"(?<![\d:])(\d{1,3}):(\d{2})(?=\s*(?:EGP|جنيه))", re.I)


# The big amount at the top of the receipt sits on the line right above its
# label. Its orange "EGP" often reads as junk ("550 cap", "مجع 400"), so the
# label finds it instead.
_HERO_LABEL = re.compile(r"مبل[غع].{0,25}(?:محول|تحويل)|transfer\s*amount", re.I)
_HERO_LINE = re.compile(
    r"^\W*(?:[^\d\s]{1,5}\s+)?(\d{1,3}(?:,\d{3})+|\d{1,7})(\.\d{2})?"
    r"\s*[^\d\s]{0,5}\W*$"
)


def hero_amount(text: str) -> str | None:
    """The amount printed big above "المبلغ المحول" / "Transfer Amount", or
    right below "تم التحويل بنجاح" (bank apps print it there)."""
    lines = [line.strip() for line in text.translate(_DIGITS).splitlines()]
    seen = set()
    for index, line in enumerate(lines):
        if _HERO_LABEL.search(line) and index:
            near = lines[index - 1]
        elif _SUCCESS.search(line) and index + 1 < len(lines):
            near = lines[index + 1]
        else:
            continue
        match = _HERO_LINE.match(near)
        whole = match.group(1).replace(",", "") if match else "0"
        if match and len(whole) > 1:
            seen.add(f"{float(whole + (match.group(2) or '')):.2f}")
    return next(iter(seen)) if len(seen) == 1 else None


_BARE = re.compile(r"^\s*(\d{1,3}(?:,\d{3})+|\d{2,6})(?:\.(\d{2}))?\s*$")
_YEAR = re.compile(r"\b(20\d\d)\b")


def bare_amount(text: str) -> str | None:
    """The big amount read without its currency: PaddleOCR sometimes drops
    the red "EGP" beside it, leaving a line that is only "571". Taken when
    exactly one such line (20 or more) is shown; phones and references are
    longer, and a year printed in the date does not count."""
    text = text.translate(_DIGITS)
    years = {int(year) for year in _YEAR.findall(text)}
    found: set[str] = set()
    for line in text.splitlines():
        match = _BARE.match(line)
        if match is None:
            continue
        value = Decimal(match.group(1).replace(",", "") + "." + (match.group(2) or "0"))
        if value >= 20 and not (value == int(value) and int(value) in years):
            found.add(f"{value:.2f}")
    return found.pop() if len(found) == 1 else None


_BANK_APP = re.compile(r"beneficiar|transaction|posted|credited|debit", re.I)
_GROUPED = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]{1,2}\d{3})+)(?:\.(\d{2}))?(?![\d,])")


def bank_app_amount(text: str) -> str | None:
    """A bank app's transfer screen ("Transaction has been posted to
    beneficiary") prints "1,096" with its currency elsewhere or not read.
    Taken when the screen shows such transfer words and exactly one amount
    written with a thousands separator ("1.,096" is read noise for "1,096")."""
    text = text.translate(_DIGITS)
    if not _BANK_APP.search(text):
        return None
    found: set[str] = set()
    for whole, cents in _GROUPED.findall(text):
        value = Decimal(re.sub(r"[.,]", "", whole) + "." + (cents or "0"))
        if value >= 20:
            found.add(f"{value:.2f}")
    return found.pop() if len(found) == 1 else None


# A bank app's IPN transfer screen ("التحويل الى حساب آخر", "00 - Instant
# Payment Network IPN") prints the amount beside "القيمة" with no currency:
# "3000 القيمه" (its fee line, "10 EGP رسوم", is the only amount with EGP).
_IPN_TRANSFER = re.compile(
    r"instant\s*payment|\bIPN\b|التحويل\s*ال[يى]\s*حساب", re.I
)
_VALUE_LINE = re.compile(
    r"^\W*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\s*(?:EGP|جنيه)?\s*القيم[ةه]\W*$"
    r"|^\W*القيم[ةه]\s*:?\s*(?:EGP|جنيه)?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\W*$",
    re.M,
)


def bank_value_amount(text: str) -> str | None:
    """The amount on a bank app's IPN transfer screen, read from the line
    labelled "القيمة" ("3000 القيمه"). Only on such a screen and only when
    every labelled line agrees; like any read amount it confirms nothing
    alone: the bank SMS of exactly this amount does."""
    text = text.translate(_DIGITS)
    if not _IPN_TRANSFER.search(text):
        return None
    found: set[str] = set()
    for match in _VALUE_LINE.finditer(text):
        whole = (match.group(1) or match.group(3)).replace(",", "")
        cents = match.group(2) or match.group(4) or "0"
        value = Decimal(whole + "." + cents)
        if value >= 20:
            found.add(f"{value:.2f}")
    return found.pop() if len(found) == 1 else None


def amounts(text: str) -> set[str]:
    # OCR sometimes reads the decimal point of a small amount as ":" ("0:62 EGP").
    text = _COLON_CENTS.sub(r"\1.\2", text)
    found = set()
    for match in _AMOUNT.finditer(text):
        whole = (match.group(1) or match.group(3)).replace(",", "")
        cents = match.group(2) or match.group(4) or ""
        found.add(f"{float(whole + cents):.2f}")
    return found


# A photo of the customer's own bank SMS ("يرجى العلم أنه تم خصم مبلغ EGP
# 3000.00 من حساب ... بتاريخ 2026-11-30 19:37 ... برقم مرجعي FT26335CD19D").
_SMS_START = re.compile(
    r"يرجى\s*العلم|تم\s*خصم|تم\s*تنفيذ\s*تحويل|has\s+been\s+debited|you\s+have\s+sent",
    re.I,
)
# "تم تنفيذ تحويل لحظي من حسابكم رقم xxx5185 بمبلغ 387 جم": the amount is
# the one after "بمبلغ" (the account number comes first); "جم" is pounds.
_SMS_SUM = re.compile(
    r"بمبلغ\s*(?:EGP|جنيه|ج\.?م)?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?", re.I
)
_SMS_AMOUNT = re.compile(
    r"(?:خصم|تحويل|debited|sent)\D{0,12}?(?:EGP|جنيه|ج\.?م)?\s*"
    r"(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\s*(?:EGP|جنيه)?",
    re.I,
)
_SMS_WHEN = re.compile(r"(20\d\d)-(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})")
# Right-to-left text often comes out of the reader with the time first.
_SMS_WHEN_TIME_FIRST = re.compile(r"(\d{1,2}):(\d{2})\s+(20\d\d)-(\d{1,2})-(\d{1,2})")
# "يوم 07-12-2026 الساعة 12:55": day first, then the time.
_SMS_WHEN_DAY_FIRST = re.compile(
    r"(?<!\d)(\d{1,2})-(\d{1,2})-(20\d\d)\D{0,12}?(\d{1,2}):(\d{2})"
)
# "... إلى YOUSSEF M..... Y...... M برقم مرجعي FT..." in the same message.
_SMS_TO = re.compile(
    r"(?:إلى|الى|\bto)\s+(.{2,60}?)\s*(?:برقم|رقم\s*مرجعي|مرجعي|\bref)",
    re.I | re.S,
)
_BIDI_MARKS = re.compile("[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]")
_SMS_END = re.compile(r"للمزيد|ي[رح][جح][يى]\s*الاتصال|for\s+more|please\s+call", re.I)
_SMS_FILLER = re.compile(r"(?<!\S)(?:برقم|رقم|مرجعي|إلى|الى|بتاريخ)(?!\S)")
_SMS_REFERENCE = re.compile(
    r"(?:رقم\s*مرجعي|مرجعي|reference|ref)\D{0,6}(FT[0-9A-Z]{8,14}|\d{12})", re.I
)


def _sms_message(text: str) -> tuple[str, dict[str, str]] | None:
    """The bank SMS a photo shows, and what it says. A photo may hold
    several messages: the last one with an amount is the transfer shown."""
    # Direction marks the reader puts around Arabic words hide word ends.
    text = _BIDI_MARKS.sub("", text.translate(_DIGITS))
    starts = [match.start() for match in _SMS_START.finditer(text)]
    if not starts:
        return None
    # A message runs from its opening words to its closing line ("للمزيد،
    # يرجى الاتصال") or the next message. The kept text holds the photo read
    # twice, so without the closing line the next copy's other messages (and
    # their references) ran into this one.
    chunks = []
    for start, following in zip(starts, starts[1:] + [len(text)], strict=True):
        end = _SMS_END.search(text, start, following)
        chunks.append(text[start : end.start() if end else following])
    for chunk in reversed(chunks):
        amount = _SMS_SUM.search(chunk) or _SMS_AMOUNT.search(chunk)
        if amount is None:
            continue
        value = Decimal(
            amount.group(1).replace(",", "") + "." + (amount.group(2) or "0")
        )
        if value <= 0:
            continue
        found = {"amount": f"{value:.2f}", "currency": "EGP"}
        when = _SMS_WHEN.search(chunk)
        parts: tuple[int, ...] | None = None
        if when is not None:
            parts = tuple(int(part) for part in when.groups())
        else:
            reverse = _SMS_WHEN_TIME_FIRST.search(chunk)
            day_first = _SMS_WHEN_DAY_FIRST.search(chunk)
            if reverse is not None:
                hour, minute, year, month, day = (int(p) for p in reverse.groups())
                parts = (year, month, day, hour, minute)
            elif day_first is not None:
                day, month, year, hour, minute = (int(p) for p in day_first.groups())
                parts = (year, month, day, hour, minute)
        if parts is not None:
            year, month, day, hour, minute = parts
            if 1 <= month <= 12 and 1 <= day <= 31 and hour < 24 and minute < 60:
                found["date"] = f"{year:04d}-{month:02d}-{day:02d}"
                found["time"] = f"{hour:02d}:{minute:02d}:00"
        reference = _SMS_REFERENCE.search(chunk)
        if reference is not None:
            found["reference_number"] = reference.group(1)
        else:
            # Read right to left, "FT26335CD19D مرجعي" puts the word after
            # the number: then the message's only reference is the one.
            alone = set(_REFERENCE.findall(chunk))
            if len(alone) == 1:
                found["reference_number"] = alone.pop()
        return chunk, found
    return None


def sms_photo(text: str) -> dict[str, str] | None:
    """Amount, date, time and reference from a photo of a bank SMS that a
    customer sent instead of the InstaPay receipt."""
    message = _sms_message(text)
    return message[1] if message is not None else None


def sms_parties(text: str) -> dict[str, str]:
    """The recipient named in that same SMS ("إلى ... برقم مرجعي"), never
    one from another message in the photo."""
    message = _sms_message(text)
    if message is None:
        return {}
    match = _SMS_TO.search(message[0])
    if match is None:
        return {}
    # Read right to left the words can come out of order ("برقم YOUSSEF M
    # FT26335CD19D"): keep the name only.
    name = _REFERENCE.sub(" ", match.group(1))
    name = _SMS_FILLER.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip(" ،,.")
    # A Latin name (as banks print it) without the misread Arabic around it.
    latin = re.search(r"[A-Za-z].*", name)
    if latin is not None:
        name = latin.group(0).strip(" ،,.")
    if not re.search(r"[A-Za-z\u0621-\u064A]", name) or re.search(r"\d{3}", name):
        return {}
    return {"recipient_name": name}


def signals(text: str, second: str | None = None) -> dict[str, Any]:
    """What the plain text says about the image.

    ``second`` is the same image read in another mode; a value is only
    suggested when both readings show the same one.
    """
    text = text.translate(_DIGITS)
    other = second.translate(_DIGITS) if second is not None else None
    references = set(_REFERENCE.findall(text))
    found = {
        "brand": bool(_BRAND.search(text)),
        "success": bool(_SUCCESS.search(text)),
        "label": bool(_LABEL.search(text)),
        "amount": bool(_AMOUNT.search(text)),
        "date": bool(_DATE.search(text)),
        "reference": bool(references),
    }
    values: dict[str, str] = {}
    if other is not None:
        if len(references) == 1 and set(_REFERENCE.findall(other)) == references:
            values["reference_number"] = next(iter(references))
        stamps = _stamps(text)
        if len(stamps) == 1 and _stamps(other) == stamps:
            values["date"], values["time"] = next(iter(stamps))
        seen = amounts(text)
        if len(seen) == 1 and amounts(other) == seen:
            values["amount"], values["currency"] = next(iter(seen)), "EGP"
    # Photos of a phone often cut off the big amount, but the fee and the
    # total add up exactly: total - fee is the transfer.
    derived = transfer_from_fee(amounts(text) | (amounts(other) if other else set()))
    if derived is None:
        derived = transfer_from_total(text) or (
            transfer_from_total(other) if other else None
        )
    if derived is not None:
        values["amount"], values["currency"] = derived, "EGP"
    hero = hero_amount(text + "\n" + (other or ""))
    if hero is not None:
        values["amount"], values["currency"] = hero, "EGP"
        found["amount"] = True
    # A photo of the bank SMS itself: its wording is exact, one reading is enough.
    from_sms = sms_photo(text) or (sms_photo(other) if other else None)
    if from_sms is not None:
        values.update(from_sms)
        found["amount"] = True
        found["reference"] = found["reference"] or "reference_number" in from_sms
    # A receipt shows a reference or an amount, plus wording that says what
    # it is. A payment request looks like a receipt but moves no money.
    request = bool(_REQUEST.search(text))
    receipt = from_sms is not None or (
        (found["reference"] or found["amount"]) and sum(found.values()) >= 3
    )
    return {
        "receipt": receipt and not request,
        "payment_request": request,
        "failed": failed(text),
        "pending": pending(text),
        "found": found,
        "values": values,
        "sender": sender(text),
        "parties": (
            (sms_parties(text) or (sms_parties(other) if other else {}))
            if from_sms is not None
            else parties(text) or (parties(other) if other is not None else {})
        ),
        # Both readings: a phone or name missed by one is often in the other.
        "text": (text if other is None else text + "\n" + other)[:MAX_TEXT],
        "sms_photo": from_sms is not None,
    }


# A shop's printed bill (restaurant, delivery): items, prices, cash paid.
# Each pattern is one kind of bill wording; OCR misreads included ("Qtv").
_INVOICE_MARKS = (
    re.compile(r"فاتور[ةه]|invoice", re.I),
    re.compile(r"\bit[e]?r?m\b|\blem\s*name|الصنف", re.I),
    re.compile(r"\bq[t][yv]\b|الكمي[ةه]", re.I),
    re.compile(r"\bprice\b|السعر", re.I),
    re.compile(r"\btotal\b", re.I),
    re.compile(r"الصاف[ىي]|المدفوع\s*نقد|نقد[اًا]|\bcash\b", re.I),
    re.compile(r"خدم[ةه]\s*(?:ال)?توصيل|الطيار|delivery", re.I),
    re.compile(r"[اإ]لوردي[ةه]|المستخدم\s*كاشير|cashier", re.I),
)


def shop_invoice(text: str) -> bool:
    """A shop's bill, not a money transfer: at least two kinds of bill
    wording and no sign of a transfer (see ``transfer_words``)."""
    if transfer_words(text):
        return False
    text = text.translate(_DIGITS)
    return sum(bool(mark.search(text)) for mark in _INVOICE_MARKS) >= 2


_TRANSFER_WORDS = re.compile(
    r"تحويل|حوال[ةه]|transfer|محفظ[ةه]|wallet|@\s*instapay|EGP|جنيه|ج\.م", re.I
)


def transfer_words(text: str) -> bool:
    """Any sign of a money transfer: InstaPay, transfer or success wording,
    receipt labels, or an amount in EGP. A photo of goods with a price tag
    (a meat label) has none."""
    text = text.translate(_DIGITS)
    return any(
        pattern.search(text)
        for pattern in (_BRAND, _SUCCESS, _LABEL, _REQUEST, _AMOUNT, _TRANSFER_WORDS)
    )


def pending(text: str) -> bool:
    """A transfer that was sent and is still being settled ("قيد التنفيذ"):
    not a failure; its bank SMS may come later."""
    text = text.translate(_DIGITS)
    return bool(_PENDING.search(text)) and not failed(text)


def failed(text: str) -> bool:
    """Error wording, leaving out what would happen *if* it failed."""
    return bool(_FAILED.search(_IF_FAILED.sub(" ", text.translate(_DIGITS))))


def not_completed(text: str) -> bool:
    """A screenshot of a transfer that did not happen: an error, or the send
    form before sending, and no success wording anywhere. A pending transfer
    ("قيد التنفيذ") is not one: it waits for its bank SMS."""
    text = text.translate(_DIGITS)
    if _SUCCESS.search(text) or _PENDING.search(text) and not failed(text):
        return False
    return bool(failed(text) or _FORM.search(text))


def single(text: str) -> dict[str, Any]:
    """``signals`` for one clean reading from a model (classic PaddleOCR):
    its values count as agreed with itself, since there is no second pass."""
    read = signals(text, text)
    read["text"] = text.translate(_DIGITS)[:MAX_TEXT]
    return read


_TO = re.compile(r"^\W*(?:[اإ]ل[ىي]|to)\b", re.I)
_END = re.compile(r"powered\s*by", re.I)
_NOT_NAMES = {"ACCOUNT", "BANK", "EGP", "IPN", "INSTAPAY", "MISR", "POWERED", "XXXX"}


def _person(line: str) -> str | None:
    """A name printed in capitals: "SALMA MOHAMED GALAL" in full, or only the
    first name when the rest is masked ("YOUSSEF M***** Y******"). OCR noise
    before the name ("ke YOUSSEF ...") is skipped."""
    match = re.search(r"(?<![A-Za-z])([A-Z]{3,})(?![A-Za-z])", line)
    if match is None or match.group(1) in _NOT_NAMES:
        return None
    first = match.group(1)
    rest = re.findall(r"[A-Za-z*]{2,}", line[match.end() :])
    if any("*" in word for word in rest):
        return first
    rest = [w for w in rest if w.isupper() and w not in _NOT_NAMES]
    return " ".join([first, *rest[:4]])


def parties(text: str) -> dict[str, str]:
    """Sender name above the "to" line; recipient name and phone below it."""
    lines = text.splitlines()
    to = next((i for i, line in enumerate(lines) if _TO.match(line)), None)
    if to is None:
        # The "to" word is often lost; a masked name is always the recipient.
        masked = next(
            (i for i, line in enumerate(lines) if "*" in line and _person(line)), None
        )
        if masked is not None:
            to = masked - 1
        else:
            # Neither the "to" word nor the stars were read ("YOUSSEFM M"):
            # the recipient's phone (not inside the sender's InstaPay address)
            # with the name on the line above it.
            phone = next(
                (
                    i
                    for i, line in enumerate(lines)
                    if "@" not in line and _PHONE.search(line)
                ),
                None,
            )
            if phone is None:
                return {}
            to = phone - 2
    after: list[str] = []
    for line in lines[to + 1 :]:
        if _END.search(line):
            break
        after.append(line)
    found = {
        "sender_name": next(filter(None, map(_person, lines[: max(to, 0)])), None),
        "recipient_name": next(filter(None, map(_person, after)), None),
        "recipient_phone": next(
            (m.group(1) for m in map(_PHONE.search, after) if m), None
        ),
    }
    return {key: value for key, value in found.items() if value}


def sender(text: str) -> str | None:
    """Who sent the money, as printed: their InstaPay address or the last
    four digits of their account. None when neither can be read."""
    handle = _HANDLE.search(text)
    if handle:
        return "".join(handle.group(1).split()).casefold() + "@instapay"
    account = _ACCOUNT.search(text)
    return "account:" + account.group(1) if account else None


def _phones(text: str) -> set[str]:
    return set(_PHONE.findall(text.translate(_DIGITS)))


def shows_a_phone(text: str) -> bool:
    """Any mobile number printed at all (someone's, readable)."""
    return bool(_phones(text))


def recipient_check(text: str, name: str, phone: str | None, instapay: bool) -> str:
    """Was the receipt sent to the owner? "match", "different" or "unclear".

    The phone is the strongest sign (one misread digit tolerated). Without
    it, the owner's name is enough unless another phone number is printed.
    Bank receipts often show no phone, so there the name decides."""
    folded = text.casefold().replace("0", "o")
    name_found = bool(name) and name.casefold().replace("0", "o") in folded
    phones = _phones(text)
    if phone and any(
        len(found) == len(phone)
        and sum(a != b for a, b in zip(found, phone, strict=True)) <= 1
        for found in phones
    ):
        return "match"
    if not instapay or not phone:
        return "match" if name_found else "unclear"
    if phones:
        return "different"
    return "match" if name_found else "unclear"


def recipient_matches(text: str, name: str, phone: str | None, instapay: bool) -> bool:
    return recipient_check(text, name, phone, instapay) == "match"


def read_text(
    data: bytes, provider: Any, languages: tuple[str, ...], seconds: float = 25.0
) -> tuple[str, str] | None:
    """The enlarged image read twice (block mode, then sparse mode), or None
    when it cannot be read."""
    deadline = time.monotonic() + seconds
    try:
        image = enlarge(data)
    except (ProcessingError, OSError, ValueError):
        return None
    texts: list[str] = []
    with tempfile.TemporaryDirectory(prefix="relay-recheck-") as directory:
        source = Path(directory) / "page.png"
        image.save(source, "PNG")
        for psm in (6, 11):
            try:
                lines = provider._run_tesseract(
                    source, Path(directory) / f"ocr-{psm}", languages, psm, deadline
                )
            except ProcessingError:
                lines = ()
            texts.append("\n".join(line.text for line in lines))
        if not amounts("\n".join(texts)):
            # No amount read: maybe a photo of another phone's screen. Its
            # screen, straightened and enlarged, is read too.
            screen = straightened(data, Path(directory), provider, languages, deadline)
            if screen:
                texts[0] = (texts[0] + "\n" + screen).strip()
    return (texts[0], texts[1]) if any(texts) else None


def straightened(
    data: bytes,
    directory: Path,
    provider: Any,
    languages: tuple[str, ...],
    deadline: float,
) -> str:
    """The text of the straightened screen in a photo of a phone, or ""."""
    from relay.infrastructure.image_processing import straighten_screen

    try:
        image = straighten_screen(data)
    except (ProcessingError, OSError, ValueError):
        return ""
    if image is None or time.monotonic() >= deadline:
        return ""
    source = directory / "screen.png"
    source.write_bytes(image.data)
    try:
        lines = provider._run_tesseract(
            source, directory / "ocr-screen", languages, 6, deadline
        )
    except ProcessingError:
        return ""
    return "\n".join(line.text for line in lines)


def assess(data: bytes, provider: Any, languages: tuple[str, ...]) -> dict[str, Any]:
    """Read one image as plain text and say what it is."""
    texts = read_text(data, provider, languages)
    if texts is None:
        return {
            "receipt": False,
            "payment_request": False,
            "failed": False,
            "pending": False,
            "found": {},
            "values": {},
            "sender": None,
            "parties": {},
            "text": "",
            "sms_photo": False,
        }
    block, sparse = texts
    return signals(block + "\n" + sparse, sparse if block else None)
