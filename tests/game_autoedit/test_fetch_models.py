"""The weights the image carries are those the encoders read."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from game_autoedit.encoders import dinov2, eat, whisper

SCRIPT = Path(__file__).resolve().parents[2] / "docker" / "fetch_models.py"


@pytest.fixture(scope="module")
def models():
    spec = importlib.util.spec_from_file_location("fetch_models", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {name: revision for name, revision, _ in module.MODELS}


@pytest.mark.parametrize("encoder", [dinov2, eat, whisper])
def test_the_image_holds_the_revision_the_encoder_loads(models, encoder):
    assert models[encoder.MODEL_NAME] == encoder.REVISION
