"""Bounded deterministic image preprocessing; originals remain immutable."""

import importlib
import io
import warnings
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from relay.application.processing_errors import ProcessingError
from relay.domain.processing import PreprocessedImage, ProcessingFailure

MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_SOURCE_DIMENSION = 12_000
MAX_SOURCE_PIXELS = 20_000_000
MAX_DECODED_BYTES = 80 * 1024 * 1024
MAX_OUTPUT_DIMENSION = 2_400
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}


class PillowImagePreprocessor:
    def preprocess(self, data: bytes) -> PreprocessedImage:
        if not data or len(data) > MAX_SOURCE_BYTES:
            raise ProcessingError(ProcessingFailure.RESOURCE_LIMIT)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS
                with Image.open(io.BytesIO(data)) as probe:
                    if probe.format not in ALLOWED_FORMATS:
                        raise ProcessingError(ProcessingFailure.UNSUPPORTED_IMAGE)
                    self._check_dimensions(probe.width, probe.height)
                    probe.verify()
                with Image.open(io.BytesIO(data)) as source:
                    self._check_dimensions(source.width, source.height)
                    ImageOps.exif_transpose(source, in_place=True)
                    oriented = source
                    transformations = ["exif_orientation"]
                    if (
                        oriented.width > MAX_OUTPUT_DIMENSION
                        or oriented.height > MAX_OUTPUT_DIMENSION
                    ):
                        oriented.thumbnail(
                            (MAX_OUTPUT_DIMENSION, MAX_OUTPUT_DIMENSION),
                            Image.Resampling.LANCZOS,
                        )
                        transformations.append("bounded_resize")
                    grayscale = ImageOps.grayscale(oriented)
                    normalized = ImageOps.autocontrast(grayscale, cutoff=1)
                    transformations.extend(("grayscale", "autocontrast_1_percent"))
                    output = io.BytesIO()
                    normalized.save(
                        output, format="PNG", optimize=False, compress_level=6
                    )
                    value = output.getvalue()
                    if len(value) > MAX_OUTPUT_BYTES:
                        raise ProcessingError(ProcessingFailure.RESOURCE_LIMIT)
                    return PreprocessedImage(
                        value,
                        "image/png",
                        normalized.width,
                        normalized.height,
                        tuple(transformations),
                    )
        except ProcessingError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise ProcessingError(ProcessingFailure.RESOURCE_LIMIT) from None
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
            raise ProcessingError(ProcessingFailure.IMAGE_DECODE_FAILED) from None

    def screen(self, data: bytes) -> PreprocessedImage | None:
        """A second try for a photo of a phone screen (see straighten_screen)."""
        try:
            return straighten_screen(data)
        except Exception:  # noqa: BLE001 - a second try never breaks the first
            return None

    @staticmethod
    def _check_dimensions(width: int, height: int) -> None:
        if (
            not 1 <= width <= MAX_SOURCE_DIMENSION
            or not 1 <= height <= MAX_SOURCE_DIMENSION
            or width * height > MAX_SOURCE_PIXELS
            or width * height * 4 > MAX_DECODED_BYTES
        ):
            raise ProcessingError(ProcessingFailure.RESOURCE_LIMIT)


# A photo of another phone's screen: the bright screen is a tilted
# four-sided shape in a darker frame (hand, table). Straightened and
# enlarged, its small grey text reads far better.
SCREEN_MIN_SHARE = 0.15
SCREEN_MAX_SHARE = 0.92
SCREEN_TARGET_WIDTH = 1600


def screen_quad(gray: Any) -> Any | None:
    """The four corners (top-left, top-right, bottom-right, bottom-left) of
    the bright screen in a grayscale OpenCV image, or None when no screen
    stands out (a screenshot, a paper receipt, or nothing bright enough)."""
    np = importlib.import_module("numpy")
    cv = importlib.import_module("cv2")
    height, width = gray.shape[:2]
    blurred = cv.GaussianBlur(gray, (5, 5), 0)
    _, mask = cv.threshold(blurred, 0, 255, cv.THRESH_BINARY + cv.THRESH_OTSU)
    side = max(3, (min(width, height) // 40) | 1)
    mask = cv.morphologyEx(mask, cv.MORPH_CLOSE, np.ones((side, side), np.uint8))
    contours, _ = cv.findContours(mask, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv.contourArea)
    share = cv.contourArea(contour) / float(width * height)
    if not SCREEN_MIN_SHARE <= share <= SCREEN_MAX_SHARE:
        return None
    hull = cv.convexHull(contour)
    perimeter = cv.arcLength(hull, True)
    corners = None
    for epsilon in (0.02, 0.03, 0.05, 0.08):
        approx = cv.approxPolyDP(hull, epsilon * perimeter, True)
        if len(approx) == 4:
            corners = approx.reshape(4, 2).astype(np.float32)
            break
    if corners is None:
        corners = cv.boxPoints(cv.minAreaRect(contour)).astype(np.float32)
    sums, diffs = corners.sum(axis=1), np.diff(corners, axis=1).ravel()
    ordered = np.float32(
        [
            corners[np.argmin(sums)],
            corners[np.argmin(diffs)],
            corners[np.argmax(sums)],
            corners[np.argmax(diffs)],
        ]
    )
    if len({tuple(point) for point in ordered.tolist()}) != 4:
        return None
    return ordered


def straighten_screen(data: bytes) -> PreprocessedImage | None:
    """The screen in a photo of a phone, cut out, straightened, enlarged and
    given local contrast; None when the image shows no such screen."""
    np = importlib.import_module("numpy")
    cv = importlib.import_module("cv2")
    prepared = PillowImagePreprocessor().preprocess(data)
    gray = cv.imdecode(np.frombuffer(prepared.data, np.uint8), cv.IMREAD_GRAYSCALE)
    if gray is None:
        return None
    corners = screen_quad(gray)
    if corners is None:
        return None
    top_left, top_right, bottom_right, bottom_left = corners
    width = int(
        max(
            np.linalg.norm(top_right - top_left),
            np.linalg.norm(bottom_right - bottom_left),
        )
    )
    height = int(
        max(
            np.linalg.norm(bottom_left - top_left),
            np.linalg.norm(bottom_right - top_right),
        )
    )
    if width < 80 or height < 80:
        return None
    target = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
    warped = cv.warpPerspective(
        gray, cv.getPerspectiveTransform(corners, target), (width, height)
    )
    scale = min(3.0, SCREEN_TARGET_WIDTH / width, MAX_OUTPUT_DIMENSION / height * 2)
    if scale > 1.05:
        warped = cv.resize(
            warped, None, fx=scale, fy=scale, interpolation=cv.INTER_CUBIC
        )
    warped = cv.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(warped)
    ok, encoded = cv.imencode(".png", warped)
    if not ok:
        return None
    value = encoded.tobytes()
    if len(value) > MAX_OUTPUT_BYTES:
        return None
    return PreprocessedImage(
        value,
        "image/png",
        int(warped.shape[1]),
        int(warped.shape[0]),
        (*prepared.transformations, "screen_perspective", "clahe"),
    )
