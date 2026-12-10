"""The same photo saved twice on one phone (compressed and full size) is one
payment: once one is confirmed, the other is rejected as its copy."""

import io
from pathlib import Path

from PIL import Image
from sqlalchemy import select

import tests.test_processing as processing_tests
from relay.application.processing import ProcessingService
from relay.application.receipts import InstaPayReceiptParser
from relay.infrastructure.cli import auto_confirm, model_suggest
from relay.infrastructure.image_processing import PillowImagePreprocessor
from relay.infrastructure.processing_models import ReceiptCandidateRow
from relay.infrastructure.repositories import SqlUnitOfWork
from relay.infrastructure.same_picture import difference, same_picture
from tests.test_auto_confirm import FakeReader, _link_sms, _now, _text
from tests.test_evidence_backend import EvidenceFixture, run_receipt
from tests.test_processing import FakeOcr, upload_fixture
from tests.test_sms_verification import _send_sms

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic_receipts"


def _jpeg(picture: Image.Image, quality: int, scale: float = 1.0) -> bytes:
    size = (round(picture.width * scale), round(picture.height * scale))
    buffer = io.BytesIO()
    picture.convert("RGB").resize(size).save(buffer, "JPEG", quality=quality)
    return buffer.getvalue()


def test_same_photo_in_another_quality_matches_and_other_receipts_do_not() -> None:
    original = (FIXTURES / "clean_instapay.png").read_bytes()
    picture = Image.open(io.BytesIO(original))
    # WhatsApp's compressed copy, even a small, poor one, is the same photo.
    assert same_picture(original, _jpeg(picture, 75, 0.35))
    assert same_picture(original, _jpeg(picture, 40, 0.5))
    # A receipt of the same layout with other digits is not.
    for other in ("duplicate_reference_a", "malformed_reference", "ambiguous_amount"):
        assert not same_picture(original, (FIXTURES / f"{other}.png").read_bytes())
        gap = difference(original, (FIXTURES / f"{other}.png").read_bytes())
        assert gap is not None and gap > 90
    # Another shape (cropped, or another photo) is never the same photo.
    cropped = io.BytesIO()
    picture.crop((0, 0, 700, 720)).save(cropped, "PNG")
    assert not same_picture(original, cropped.getvalue())
    assert not same_picture(original, b"not an image")


async def _second_photo(client, app, bundle, tmp_path, monkeypatch, data, name):
    """Another photo sent by the same phone, processed like the first."""
    (tmp_path / name).write_bytes(data)
    monkeypatch.setattr(processing_tests, "FIXTURES", tmp_path)
    await upload_fixture(client, bundle, name)
    async with app.state.database.session() as session:
        service = ProcessingService(
            SqlUnitOfWork(session),
            app.state.object_storage,
            PillowImagePreprocessor(),
            FakeOcr(),
            InstaPayReceiptParser(),
            evidence_extractor=EvidenceFixture(None, "fixture"),
        )
        assert len(await service.process_pending()) == 1


async def _confirm_both(client, auth_headers, app, first):
    bundle = await _link_sms(client, auth_headers, [first], "photo-sms-phone")
    # Two SMS of the amount: even with one free, a copy of the photo is a copy.
    body = "notice: You have received EGP 410.00 via InstaPay"
    await _send_sms(client, bundle, body, _now())
    await _send_sms(client, bundle, body, _now())
    await model_suggest(
        app.state.database,
        app.state.object_storage,
        FakeReader({"amount": "410.00", "currency": "EGP", "reference_number": None}),
        10,
    )
    await _text(app)
    async with app.state.database.session() as session:
        for row in await session.scalars(select(ReceiptCandidateRow)):
            resolution = dict(row.resolution_result)
            fields = dict(resolution["fields"])
            fields["reference_number"] = {
                **fields["reference_number"],
                "value": None,
                "candidates": [],
            }
            row.resolution_result = resolution | {"fields": fields}
        await session.commit()
    return await auto_confirm(
        app.state.database, app.state.object_storage, app.state.settings
    )


async def test_the_same_photo_again_is_rejected_as_a_copy(
    client, auth_headers, app, tmp_path, monkeypatch
):
    first, bundle = await run_receipt(client, auth_headers, app, "photo-a")
    picture = Image.open(FIXTURES / "clean_instapay.png").convert("RGB")
    # The same photo, recompressed (the bytes differ, the size is the same).
    buffer = io.BytesIO()
    Image.open(io.BytesIO(_jpeg(picture, 45))).save(buffer, "PNG")
    await _second_photo(
        client, app, bundle, tmp_path, monkeypatch, buffer.getvalue(), "again.png"
    )
    counts = await _confirm_both(client, auth_headers, app, first)
    assert counts["sms_day"] == 1 and counts["copies"] == 1
    async with app.state.database.session() as session:
        rows = {
            str(row.id): (row.review_status, row.resolution_result)
            for row in await session.scalars(select(ReceiptCandidateRow))
        }
    assert rows.pop(first["id"])[0] == "AUTO_ACCEPTED"
    [(status, resolution)] = rows.values()
    assert status == "REJECTED" and resolution["rejected_reason"] == "copy"
    assert resolution["possible_repeat"]["kind"] == "image"
    assert resolution["same_photo"]["same"] is True


async def test_another_photo_with_the_same_amount_still_waits(
    client, auth_headers, app, tmp_path, monkeypatch
):
    first, bundle = await run_receipt(client, auth_headers, app, "photo-b")
    other = (FIXTURES / "duplicate_reference_a.png").read_bytes()
    await _second_photo(client, app, bundle, tmp_path, monkeypatch, other, "b.png")
    counts = await _confirm_both(client, auth_headers, app, first)
    assert counts["copies"] == 0 and counts["waiting"] == 1
    async with app.state.database.session() as session:
        waiting = [
            (row.review_status, row.resolution_result)
            for row in await session.scalars(select(ReceiptCandidateRow))
            if str(row.id) != first["id"]
        ]
    [(status, resolution)] = waiting
    assert status == "NEEDS_REVIEW" and resolution["same_photo"]["same"] is False
