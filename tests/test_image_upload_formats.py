"""Uploads Pillow must never decode: phone JPEG frames only, and EXIF that
does not stall the reader (Pillow security fixes, phase 2 review)."""

import io
import struct
import time
import zlib

import pytest
from PIL import Image

from relay.application.processing_errors import ProcessingError
from relay.domain.binary_objects import BinaryRejected, inspect_image
from relay.infrastructure.image_processing import PillowImagePreprocessor


def _jpeg_with_frame(marker: int, width: int = 3000, height: int = 2000) -> bytes:
    frame = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    segment = bytes((0xFF, marker)) + struct.pack(">H", 2 + len(frame)) + frame
    return b"\xff\xd8" + segment + b"\xff\xd9"


def test_phone_jpeg_frames_are_accepted() -> None:
    for marker in (0xC0, 0xC1, 0xC2):
        assert inspect_image(_jpeg_with_frame(marker)) == ("image/jpeg", 3000, 2000)
    buffer = io.BytesIO()
    Image.new("RGB", (64, 32)).save(buffer, "JPEG")
    assert inspect_image(buffer.getvalue()) == ("image/jpeg", 64, 32)


@pytest.mark.parametrize("marker", [0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCF])
def test_lossless_hierarchical_and_arithmetic_jpegs_are_refused(marker: int) -> None:
    with pytest.raises(BinaryRejected) as error:
        inspect_image(_jpeg_with_frame(marker))
    assert error.value.reason == "unsupported_or_spoofed_image"


def test_a_png_with_a_padded_exif_chunk_does_not_stall_the_reader() -> None:
    buffer = io.BytesIO()
    Image.new("L", (100, 100)).save(buffer, "PNG")
    png = buffer.getvalue()
    payload = b"Exif\x00\x00" * 300_000 + b"MM\x00*\x00\x00\x00\x08\x00\x00"
    crc = zlib.crc32(b"eXIf" + payload) & 0xFFFFFFFF
    chunk = struct.pack(">I", len(payload)) + b"eXIf" + payload + struct.pack(">I", crc)
    data = png[:33] + chunk + png[33:]
    assert inspect_image(data)[0] == "image/png"
    started = time.monotonic()
    try:
        PillowImagePreprocessor().preprocess(data)
    except ProcessingError:
        pass
    # Pillow 12.3 spent ~10 s here (quadratic EXIF marker stripping).
    assert time.monotonic() - started < 5
