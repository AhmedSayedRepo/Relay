"""Experiment on one photo: which free local reader reads its Arabic digits
(٠١٢٣…) right? Read-only; nothing in the database changes.

Readers: the Arabic recogniser in use (PP-OCRv5 mobile), the older one
(PP-OCRv4 mobile, from its file; once with its own dictionary, once with
PaddleOCR's arabic_dict.txt) and Tesseract with Arabic only. Each reads the
photo, every form the retry uses (turned, cropped, enhanced), and the line
with "جنيه" cut out and enlarged 2x and 3x.

The container has no internet: fetch the files on the host first into
/opt/relay-hf/rapidocr, then from ~/Relay:

    sudo ./deploy/dc.sh --profile reader run --rm -v /opt/relay-hf:/hf:ro \\
        -v "$PWD/tools:/tools:ro" ppocr python /tools/arabic_digits_try.py <id>
"""

from __future__ import annotations

import asyncio
import io
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

ROOT = "/hf/rapidocr"
V4_FILE = f"{ROOT}/arabic_PP-OCRv4_rec_mobile.onnx"
DICT_FILE = f"{ROOT}/arabic_dict.txt"
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "0123456789" * 2)
KEYWORDS = ("جنيه", "تحويل", "الي", "إلى", "EGP")

Reader = Callable[[Any], list[tuple[list[list[float]], str]]]


def _rapid(params: dict[str, Any]) -> Reader:
    import numpy
    from rapidocr import RapidOCR  # type: ignore[import-not-found]

    engine = RapidOCR(params=params)

    def read(picture: Any) -> list[tuple[list[list[float]], str]]:
        result = engine(numpy.asarray(picture))
        boxes = getattr(result, "boxes", None)
        texts = getattr(result, "txts", None)
        boxes = () if boxes is None else boxes
        texts = () if texts is None else texts
        return [
            ([[float(x), float(y)] for x, y in box], str(text))
            for box, text in zip(boxes, texts, strict=False)
            if text
        ]

    return read


def _tesseract(psm: str) -> Reader:
    def read(picture: Any) -> list[tuple[list[list[float]], str]]:
        buffer = io.BytesIO()
        picture.save(buffer, format="PNG")
        try:
            done = subprocess.run(
                [
                    os.environ.get("OCR_TESSERACT_EXECUTABLE", "tesseract"),
                    "stdin",
                    "stdout",
                    "-l",
                    "ara",
                    "--psm",
                    psm,
                ],
                input=buffer.getvalue(),
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return []
        text = done.stdout.decode("utf-8", "ignore")
        return [([], line) for line in text.splitlines() if line.strip()]

    return read


def readers() -> Iterator[tuple[str, Callable[[], Reader]]]:
    from rapidocr import LangRec, ModelType, OCRVersion

    arabic = {"Rec.lang_type": LangRec.ARABIC, "Rec.model_type": ModelType.MOBILE}
    yield "v5_arabic", lambda: _rapid(arabic | {"Rec.ocr_version": OCRVersion.PPOCRV5})
    v4 = arabic | {"Rec.ocr_version": OCRVersion.PPOCRV4, "Rec.model_path": V4_FILE}
    yield "v4_arabic", lambda: _rapid(v4)
    yield "v4_arabic_dict", lambda: _rapid(v4 | {"Rec.rec_keys_path": DICT_FILE})
    yield "tesseract_ara", lambda: _tesseract("6")


def _line_box(found: list[tuple[list[list[float]], str]]) -> tuple[float, ...] | None:
    """The box of the text with "جنيه" (the transfer line), from v5_arabic."""
    for box, text in found:
        if "جنيه" in text and box:
            xs = [point[0] for point in box]
            ys = [point[1] for point in box]
            return min(xs), min(ys), max(xs), max(ys)
    return None


def forms(picture: Any, line: tuple[float, ...] | None) -> Iterator[tuple[str, Any]]:
    from PIL import Image

    from relay.infrastructure.ppocr_reader import variants

    yield "original", picture
    yield from variants(picture)
    if line is not None:
        left, top, right, bottom = line
        pad = (bottom - top) * 0.6
        crop = picture.crop(
            (
                max(0, left - pad * 4),
                max(0, top - pad),
                min(picture.width, right + pad * 4),
                min(picture.height, bottom + pad),
            )
        )
        for scale in (2, 3):
            size = (crop.width * scale, crop.height * scale)
            yield f"line_{scale}x", crop.resize(size, Image.Resampling.LANCZOS)


def _report(name: str, rule: str, found: list[Any], seconds: float) -> str:
    texts = [text for _, text in found]
    joined = re.sub(r"\s+", "", " ".join(texts)).translate(DIGITS)
    hits = [
        label
        for label, want in (("620", "620"), ("phone", "01153127737"))
        if want in joined
    ]
    lines = [text for text in texts if any(word in text for word in KEYWORDS)][:3]
    return (
        f"{name:15} {rule:14} {seconds:5.1f}s "
        f"{'+'.join(hits) or '-':10} | " + " / ".join(lines)
    )


async def storage_key(settings: Any, candidate: str) -> str | None:
    from sqlalchemy import select

    from relay.infrastructure.binary_models import BinaryObjectRow
    from relay.infrastructure.database import Database
    from relay.infrastructure.processing_models import ReceiptCandidateRow

    database = Database(settings)
    try:
        async with database.session() as session:
            return await session.scalar(
                select(BinaryObjectRow.storage_key)
                .join(
                    ReceiptCandidateRow,
                    BinaryObjectRow.id == ReceiptCandidateRow.object_id,
                )
                .where(ReceiptCandidateRow.id == UUID(candidate))
            )
    finally:
        await database.close()


def main(candidate: str) -> None:
    from relay.infrastructure.config import load_settings
    from relay.infrastructure.florence_eval import MAX_IMAGE_BYTES, _open
    from relay.infrastructure.object_storage import FilesystemObjectStorage

    settings = load_settings()
    key = asyncio.run(storage_key(settings, candidate))
    if key is None:
        print("No such receipt.")
        return
    storage = FilesystemObjectStorage(settings.object_storage_root)
    picture = _open(storage.read(key, MAX_IMAGE_BYTES))
    for name in (V4_FILE, DICT_FILE):
        print(("found  " if os.path.isfile(name) else "MISSING ") + name)
    line: tuple[float, ...] | None = None
    for name, make in readers():
        try:
            read = make()
        except Exception as error:  # noqa: BLE001 - one reader, not the rest
            print(f"{name:15} could not load: {type(error).__name__}: {error}"[:300])
            continue
        if name == "v5_arabic":
            line = _line_box(read(picture))
            print(f"transfer line box: {line}")
        for rule, form in forms(picture, line):
            started = time.monotonic()
            try:
                found = read(form)
            except Exception as error:  # noqa: BLE001 - one form, not the rest
                print(f"{name:15} {rule:14} error: {type(error).__name__}")
                continue
            print(_report(name, rule, found, time.monotonic() - started), flush=True)
        del read


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: arabic_digits_try.py <receipt id>")
    main(sys.argv[1])
