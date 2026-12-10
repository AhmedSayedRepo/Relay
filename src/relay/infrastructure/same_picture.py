"""The same photo saved twice in different quality.

WhatsApp can leave one photo on the phone twice: compressed (1280 px) and
at full camera size (an HD send, or sent again as a file). The bytes differ,
so the upload does not see a repeat. Brought to one size, blurred a little
and with brightness and contrast evened out, the two match almost pixel for
pixel, while two different receipts of the same app differ clearly where
their amount, reference or time are printed. Measured on receipts of one
layout: the same photo scores at most about 30 (even a quarter-size,
quality-30 copy), two different receipts at least about 105.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageFilter, ImageOps

WIDTH = 480
BLOCK = 12
SAME_BELOW = 50.0  # the largest block difference two copies of a photo reach
ASPECT_TOLERANCE = 0.015


def _gray(data: bytes) -> Image.Image:
    picture = Image.open(io.BytesIO(data))
    picture.draft("L", (WIDTH * 2, WIDTH * 2))  # a big JPEG decodes small
    return ImageOps.exif_transpose(picture).convert("L")


def difference(first: bytes, second: bytes) -> float | None:
    """The largest difference between matching blocks of the two photos,
    evened out; None when their shapes differ (not the same photo)."""
    one, two = _gray(first), _gray(second)
    ratio_one, ratio_two = one.width / one.height, two.width / two.height
    if abs(ratio_one - ratio_two) / ratio_one > ASPECT_TOLERANCE:
        return None
    height = max(BLOCK, round(WIDTH * one.height / one.width))
    sides = []
    for picture in (one, two):
        small = picture.resize((WIDTH, height), Image.Resampling.LANCZOS)
        values = np.asarray(small.filter(ImageFilter.GaussianBlur(1)), np.float32)
        sides.append((values - values.mean()) / max(float(values.std()), 1.0) * 50)
    gap = np.abs(sides[0] - sides[1])
    rows, columns = (height // BLOCK) * BLOCK, (WIDTH // BLOCK) * BLOCK
    blocks = gap[:rows, :columns].reshape(rows // BLOCK, BLOCK, columns // BLOCK, BLOCK)
    return float(blocks.mean(axis=(1, 3)).max())


def same_picture(first: bytes, second: bytes) -> bool:
    """Both are the same photo, whatever their size and compression."""
    try:
        gap = difference(first, second)
    except (OSError, ValueError, Image.DecompressionBombError):
        return False
    return gap is not None and gap < SAME_BELOW
