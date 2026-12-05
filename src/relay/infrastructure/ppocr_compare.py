"""Experiment: would PP-OCRv6 medium read amounts better than what runs now?

Read-only. Nothing in the database changes and no live rule uses it.

Engines compared on the same photos (whole photo, one read each):
  v6_small   - the first reader today (RapidOCR's default)
  v5_server  - the strong reader the retry uses today
  v6_medium  - the candidate (PP-OCRv6's best tier)

1. Known answers: confirmed receipts; each engine's amount is graded
   ok / miss / wrong against the confirmed amount, with seconds per photo.
2. PaddleOCR failures: photos whose strong retry failed are read again the
   same way (rotations, crops, enhance) by each engine in turn, one loaded at
   a time (--engines, default all: the three above, v5_arabic, tesseract);
   an amount counts
   only when it is exactly a waiting bank-SMS amount and the recipient is
   not someone else.

The ppocr container has no internet: fetch the model files on the host
into /opt/relay-hf/rapidocr (see ENGINES below), then run:

    ./deploy/dc.sh --profile reader run --rm -v /opt/relay-hf:/hf ppocr \\
        python -m relay.infrastructure.ppocr_compare --known 60 --failed 40
"""

from __future__ import annotations

import argparse
import asyncio
import time
from collections.abc import Callable
from decimal import Decimal
from functools import lru_cache
from typing import Any

from sqlalchemy import select

from relay.domain.processing import ReviewStatus
from relay.infrastructure.binary_models import BinaryObjectRow
from relay.infrastructure.config import load_settings
from relay.infrastructure.database import Database
from relay.infrastructure.florence_eval import (
    MAX_IMAGE_BYTES,
    RETRY_READ,
    _money,
    _open,
    _save,
)
from relay.infrastructure.object_storage import FilesystemObjectStorage
from relay.infrastructure.processing_models import ReceiptCandidateRow

MODEL_ROOT = "/hf/rapidocr"
Reader = Callable[[Any], dict[str, str]]


# name -> (detection file, recognition file) in MODEL_ROOT; None: the
# models already inside the image (RapidOCR's default, PP-OCRv6 small).
# The container has no internet, so the files are fetched on the host first:
#   base=https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx
#   for f in PP-OCRv6/det/PP-OCRv6_det_medium.onnx \
#     PP-OCRv6/rec/PP-OCRv6_rec_medium.onnx \
#     PP-OCRv5/det/ch_PP-OCRv5_det_server.onnx \
#     PP-OCRv5/rec/ch_PP-OCRv5_rec_server.onnx; do
#     curl -fL -o /opt/relay-hf/rapidocr/$(basename $f) $base/$f; done
ENGINES: dict[str, tuple[str, str] | None] = {
    "v6_small": None,
    "v5_server": ("ch_PP-OCRv5_det_server.onnx", "ch_PP-OCRv5_rec_server.onnx"),
    "v6_medium": ("PP-OCRv6_det_medium.onnx", "PP-OCRv6_rec_medium.onnx"),
}


def params(files: tuple[str, str], root: str = MODEL_ROOT) -> dict[str, Any]:
    from rapidocr import ModelType, OCRVersion  # type: ignore[import-not-found]

    det, rec = files
    v6 = det.startswith("PP-OCRv6")
    return {
        "Det.ocr_version": OCRVersion.PPOCRV6 if v6 else OCRVersion.PPOCRV5,
        "Det.model_type": ModelType.MEDIUM if v6 else ModelType.SERVER,
        "Det.model_path": f"{root}/{det}",
        "Rec.ocr_version": OCRVersion.PPOCRV6 if v6 else OCRVersion.PPOCRV5,
        "Rec.model_type": ModelType.MEDIUM if v6 else ModelType.SERVER,
        "Rec.model_path": f"{root}/{rec}",
    }


def _reader(engine: Any) -> Reader:
    def read(picture: Any) -> dict[str, str]:
        import numpy

        from relay.infrastructure.ppocr_reader import lines

        result = engine(numpy.asarray(picture))
        text = "\n".join(
            lines(getattr(result, "boxes", None), getattr(result, "txts", None))
        )
        return {"text": text, "latin": text}

    return read


# Also tried on the failures (not on known answers): the Arabic recogniser the
# first read uses next to v6 small, and Tesseract (Arabic + English).
EXTRA = ("v5_arabic", "tesseract")


def _tesseract(picture: Any) -> dict[str, str]:
    import io
    import os
    import subprocess

    buffer = io.BytesIO()
    picture.save(buffer, format="PNG")
    try:
        done = subprocess.run(
            [
                os.environ.get("OCR_TESSERACT_EXECUTABLE", "tesseract"),
                "stdin",
                "stdout",
                "-l",
                "ara+eng",
            ],
            input=buffer.getvalue(),
            capture_output=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        # One slow form reads as nothing; it must not end the whole run.
        return {"text": "", "latin": ""}
    text = done.stdout.decode("utf-8", "ignore")
    return {"text": text, "latin": text}


def load(name: str) -> Reader:
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    if name == "tesseract":
        return _tesseract
    if name == "v5_arabic":
        return _reader(
            RapidOCR(
                params={
                    "Rec.lang_type": LangRec.ARABIC,
                    "Rec.ocr_version": OCRVersion.PPOCRV5,
                    "Rec.model_type": ModelType.MOBILE,
                }
            )
        )
    files = ENGINES[name]
    return _reader(RapidOCR() if files is None else RapidOCR(params=params(files)))


@lru_cache(maxsize=1)
def readers() -> dict[str, Reader]:
    return {name: load(name) for name in ENGINES}


async def _rows(database: Database, where: Any, limit: int) -> list[Any]:
    async with database.session() as session:
        return list(
            (
                await session.execute(
                    select(
                        ReceiptCandidateRow.id,
                        BinaryObjectRow.storage_key,
                        ReceiptCandidateRow.resolution_result,
                    )
                    .join(
                        BinaryObjectRow,
                        BinaryObjectRow.id == ReceiptCandidateRow.object_id,
                    )
                    .where(where)
                    .order_by(ReceiptCandidateRow.created_at.desc())
                    .limit(limit)
                )
            ).all()
        )


async def known(
    database: Database, storage: FilesystemObjectStorage, limit: int
) -> dict[str, Any]:
    from relay.infrastructure.cli import _paddle_amount
    from relay.infrastructure.reader_eval import expected

    if limit <= 0:
        return {"counts": {}, "seconds_each": {}, "cases": []}
    rows = await _rows(
        database,
        ReceiptCandidateRow.review_status == ReviewStatus.AUTO_ACCEPTED.value,
        limit * 3,
    )
    names = list(readers())
    counts = {name: {"ok": 0, "miss": 0, "wrong": 0} for name in names}
    seconds = {name: 0.0 for name in names}
    cases: list[dict[str, Any]] = []
    for candidate_id, storage_key, resolution in rows:
        want = _money((expected(resolution) or {}).get("amount"))
        if want is None:
            continue
        try:
            picture = _open(storage.read(storage_key, MAX_IMAGE_BYTES))
        except Exception:  # noqa: BLE001 - one unreadable file, not the run
            continue
        case: dict[str, Any] = {"id": str(candidate_id), "want": want}
        for name, read in readers().items():
            started = time.monotonic()
            reading = await asyncio.to_thread(read, picture)
            spent = time.monotonic() - started
            seconds[name] += spent
            got = _money(_paddle_amount(reading["text"], None))
            verdict = "miss" if got is None else "ok" if got == want else "wrong"
            counts[name][verdict] += 1
            case[name] = {"got": got, "verdict": verdict, "seconds": round(spent, 1)}
        cases.append(case)
        print(
            f"known {candidate_id} want={want} "
            + " ".join(f"{n}={case[n]['got']}:{case[n]['verdict']}" for n in names),
            flush=True,
        )
        if len(cases) >= limit:
            break
    each = {n: round(seconds[n] / len(cases), 1) if cases else None for n in names}
    return {"counts": counts, "seconds_each": each, "cases": cases}


async def failed(
    database: Database,
    storage: FilesystemObjectStorage,
    limit: int,
    engines: list[str],
) -> dict[str, Any]:
    """Each engine in turn reads every failed photo in every form (rotations,
    crops, enhance), loaded one at a time so they never share the memory."""
    from relay.infrastructure.email_settings import recipient
    from relay.infrastructure.ppocr_reader import try_variants

    async with database.session() as session:
        owner = await recipient(session)
    rows = await _rows(
        database,
        ReceiptCandidateRow.resolution_result[RETRY_READ]["state"].as_string()
        == "failed",
        limit,
    )
    by_id: dict[str, dict[str, Any]] = {}
    found = {name: 0 for name in engines}
    seconds = {name: 0.0 for name in engines}
    for name in engines:
        read = load(name)
        for candidate_id, storage_key, resolution in rows:
            marked = (resolution or {}).get(RETRY_READ) or {}
            amounts = [Decimal(str(value)) for value in marked.get("amounts") or ()]
            try:
                picture = _open(storage.read(storage_key, MAX_IMAGE_BYTES))
            except Exception:  # noqa: BLE001 - one unreadable file, not the run
                continue
            started = time.monotonic()
            rule, _, proven, tries = await asyncio.to_thread(
                try_variants, picture, amounts, owner, read
            )
            spent = time.monotonic() - started
            seconds[name] += spent
            found[name] += proven is not None
            seen = sorted({str(t["amount"]) for t in tries if t.get("amount")})
            case = by_id.setdefault(
                str(candidate_id),
                {"id": str(candidate_id), "waiting": [f"{a:.2f}" for a in amounts]},
            )
            case[name] = {
                "proven": proven,
                "rule": rule,
                "seen": seen,
                "seconds": round(spent, 1),
            }
            print(
                f"failed {name} {candidate_id} proven={proven} rule={rule} "
                f"seen={seen} {spent:.1f}s",
                flush=True,
            )
        del read  # free this engine before loading the next
    cases = list(by_id.values())
    only = {
        name: sum(
            1
            for case in cases
            if (case.get(name) or {}).get("proven")
            and not any(
                (case.get(other) or {}).get("proven")
                for other in engines
                if other != name
            )
        )
        for name in engines
    }
    any_found = sum(
        1 for case in cases if any((case.get(n) or {}).get("proven") for n in engines)
    )
    each = {n: round(seconds[n] / len(cases), 1) if cases else None for n in engines}
    return {
        "tried": len(cases),
        "found": found,
        "only": only,
        "any": any_found,
        "seconds_each": each,
        "cases": cases,
    }


async def main(
    known_limit: int, failed_limit: int, out: str, engines: list[str]
) -> None:
    settings = load_settings()
    database = Database(settings)
    storage = FilesystemObjectStorage(settings.object_storage_root)
    try:
        result: dict[str, Any] = {
            "known": await known(database, storage, known_limit),
            "failed": await failed(database, storage, failed_limit, engines),
        }
    finally:
        await database.close()
    _save(out, result)
    k, f = result["known"], result["failed"]
    print("")
    for name, count in k["counts"].items():
        print(
            f"{name}: ok {count['ok']}, miss {count['miss']}, "
            f"WRONG {count['wrong']}, {k['seconds_each'][name]}s each"
        )
    for name in engines:
        print(
            f"failures, {name} in every form: found {f['found'][name]} of "
            f"{f['tried']} (only it: {f['only'][name]}), "
            f"{f['seconds_each'][name]}s each"
        )
    print(f"found by any engine: {f['any']} of {f['tried']} | details {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--known", type=int, default=60)
    parser.add_argument("--failed", type=int, default=40)
    parser.add_argument("--out", default="/hf/ppocr-compare.json")
    parser.add_argument(
        "--engines",
        default=",".join((*ENGINES, *EXTRA)),
        help="engines for the failures, one after another (default: all)",
    )
    args = parser.parse_args()
    chosen = [n for n in args.engines.split(",") if n in ENGINES or n in EXTRA]
    asyncio.run(main(args.known, args.failed, args.out, chosen))
