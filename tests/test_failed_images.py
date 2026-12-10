"""Failed images: read again, straightened screens, and Review for the rest."""

import io
from datetime import UTC, datetime
from typing import Any

import cv2
import numpy as np
import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select, update

from relay.application.processing import UNREADABLE_EVIDENCE, ProcessingService
from relay.application.processing_errors import ProcessingError
from relay.application.receipts import InstaPayReceiptParser
from relay.domain.processing import PreprocessedImage, ProcessingFailure
from relay.infrastructure.image_processing import (
    PillowImagePreprocessor,
    straighten_screen,
)
from relay.infrastructure.processing_models import (
    ProcessingJobRow,
    ReceiptCandidateRow,
)
from relay.infrastructure.repositories import SqlUnitOfWork
from tests.test_binary_objects import provision
from tests.test_processing import (
    FIXTURES,
    FakeOcr,
    receipt_document,
    upload_fixture,
)


def screen_photo() -> bytes:
    """A dark frame holding a tilted bright "screen" with dark lines on it."""
    canvas = np.full((1200, 900), 40, np.uint8)
    corners = np.int32([[260, 140], [700, 190], [640, 1080], [190, 1030]])
    cv2.fillConvexPoly(canvas, corners, 235)
    for row in range(260, 960, 90):
        cv2.line(canvas, (280, row), (560, row + 20), 60, 6)
    buffer = io.BytesIO()
    Image.fromarray(canvas).save(buffer, "JPEG", quality=92)
    return buffer.getvalue()


def test_screen_in_a_photo_is_straightened() -> None:
    image = straighten_screen(screen_photo())
    assert image is not None
    assert "screen_perspective" in image.transformations
    assert image.width >= 1000 and image.height > image.width
    # A screenshot fills the whole frame: nothing to straighten.
    screenshot = (FIXTURES / "clean_instapay.png").read_bytes()
    assert straighten_screen(screenshot) is None
    assert PillowImagePreprocessor().screen(b"not an image") is None


class EmptyOcr(FakeOcr):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, ...]] = []

    async def extract(self, image, requested_languages, timeout_seconds):
        self.calls.append(image.transformations)
        raise ProcessingError(ProcessingFailure.OCR_EMPTY)


class ScreenOnlyOcr(FakeOcr):
    """Reads nothing from the photo, the receipt from its straightened screen."""

    async def extract(self, image, requested_languages, timeout_seconds):
        if "screen_perspective" not in image.transformations:
            raise ProcessingError(ProcessingFailure.OCR_EMPTY)
        return await super().extract(image, requested_languages, timeout_seconds)


class ScreenPreprocessor(PillowImagePreprocessor):
    def screen(self, data: bytes) -> PreprocessedImage | None:
        plain = self.preprocess(data)
        return PreprocessedImage(
            plain.data,
            plain.content_type,
            plain.width,
            plain.height,
            (*plain.transformations, "screen_perspective"),
        )


async def run_once(app: Any, ocr: FakeOcr, preprocessor: Any) -> None:
    async with app.state.database.session() as session:
        service = ProcessingService(
            SqlUnitOfWork(session),
            app.state.object_storage,
            preprocessor,
            ocr,
            InstaPayReceiptParser(),
        )
        assert await service.process_one() is not None


@pytest.mark.asyncio
async def test_unreadable_image_goes_to_review_for_typing(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    _, bundle = await provision(client, auth_headers, "unreadable")
    await upload_fixture(client, bundle, "clean_instapay.png")
    ocr = EmptyOcr()
    await run_once(app, ocr, ScreenPreprocessor())
    # The photo, then its straightened screen.
    assert len(ocr.calls) == 2 and "screen_perspective" in ocr.calls[1]
    async with app.state.database.session() as session:
        job = await session.scalar(select(ProcessingJobRow))
        candidate = await session.scalar(select(ReceiptCandidateRow))
        assert job is not None and candidate is not None
        assert job.status == "NEEDS_REVIEW" and job.failure_code is None
        assert candidate.review_status == "NEEDS_REVIEW"
        assert candidate.receipt_type == "INSTAPAY_TRANSFER_RECEIPT"
        assert (
            UNREADABLE_EVIDENCE in candidate.machine_result["classification_evidence"]
        )
        resolution = candidate.resolution_result
        assert "amount" in resolution["blocking_fields"]
        assert resolution["fields"]["amount"]["value"] is None
        candidate_id = str(candidate.id)
    listed = await client.get(
        "/api/v1/receipts?review_status=NEEDS_REVIEW", headers=auth_headers
    )
    assert [item["id"] for item in listed.json()["items"]] == [candidate_id]


@pytest.mark.asyncio
async def test_straightened_screen_is_read_when_the_photo_is_not(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    _, bundle = await provision(client, auth_headers, "screen-read")
    await upload_fixture(client, bundle, "clean_instapay.png")
    await run_once(app, ScreenOnlyOcr(receipt_document()), ScreenPreprocessor())
    async with app.state.database.session() as session:
        candidate = await session.scalar(select(ReceiptCandidateRow))
        assert candidate is not None
        assert candidate.receipt_type == "INSTAPAY_TRANSFER_RECEIPT"
        assert UNREADABLE_EVIDENCE not in candidate.machine_result.get(
            "classification_evidence", []
        )
        fields = candidate.resolution_result["fields"]
        assert fields["amount"]["candidates"]


@pytest.mark.asyncio
async def test_any_failed_image_can_be_read_again(
    client: AsyncClient, auth_headers: dict[str, str], app: Any
) -> None:
    _, bundle = await provision(client, auth_headers, "retry-any")
    await upload_fixture(client, bundle, "clean_instapay.png")
    async with app.state.database.session() as session:
        job = await session.scalar(select(ProcessingJobRow))
        assert job is not None
        job_id = job.id
        await session.execute(
            update(ProcessingJobRow)
            .where(ProcessingJobRow.id == job_id)
            .values(
                status="FAILED",
                failure_code="OCR_EMPTY",
                attempt_count=1,
                max_attempts=3,
                completed_at=datetime.now(UTC),
            )
        )
        await session.commit()
    retried = await client.post(
        f"/api/v1/processing/jobs/{job_id}/retry", headers=auth_headers
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "PENDING"
    # Five attempts in all, then no more.
    async with app.state.database.session() as session:
        await session.execute(
            update(ProcessingJobRow)
            .where(ProcessingJobRow.id == job_id)
            .values(
                status="FAILED",
                failure_code="OCR_EMPTY",
                attempt_count=5,
                max_attempts=5,
            )
        )
        await session.commit()
    refused = await client.post(
        f"/api/v1/processing/jobs/{job_id}/retry", headers=auth_headers
    )
    assert refused.status_code == 409
