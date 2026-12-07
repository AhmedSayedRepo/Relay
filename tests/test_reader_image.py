"""The reader image tells the readers where their models are."""

from pathlib import Path


def test_reader_image_sets_the_model_folders() -> None:
    text = (Path(__file__).resolve().parents[1] / "Dockerfile.reader").read_text()
    final = text.rsplit("FROM ", 1)[1]  # the image that runs, not the deps stage
    for setting in (
        "RELAY_CLIP_DIR=/opt/clip",
        "RELAY_BASE_MODEL_DIR=/opt/donut-base",
        "RELAY_MODEL_DIR=/model",
        "HF_HUB_OFFLINE=1",
        "TRANSFORMERS_OFFLINE=1",
        "HOME=/tmp",
    ):
        assert setting in final, setting
