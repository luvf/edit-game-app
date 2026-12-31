"""docker/seed.sh puts the image's run and splitter in the cache volume, once."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "docker" / "seed.sh"
RUNS = sorted((SCRIPT.parents[1] / "autoedit_seed").glob("runs/*/"))


def _seed(root: Path) -> Path:
    seed = root / "seed"
    (seed / "runs" / "fusion_v4").mkdir(parents=True)
    (seed / "runs" / "fusion_v4" / "best.pt").write_text("image")
    (seed / "splitter").mkdir()
    (seed / "splitter" / "model.joblib").write_text("image")
    return seed


def _run(seed: Path, cache: Path) -> str:
    env = {**os.environ, "SEED": str(seed), "GAME_AUTOEDIT_CACHE": str(cache)}
    done = subprocess.run(
        ["sh", str(SCRIPT)], env=env, check=True, capture_output=True, text=True
    )
    return done.stdout


class TestSeed:
    def test_fills_an_empty_cache(self, tmp_path):
        seed, cache = _seed(tmp_path), tmp_path / "cache"

        out = _run(seed, cache)

        assert (cache / "runs" / "fusion_v4" / "best.pt").read_text() == "image"
        assert (cache / "splitter" / "model.joblib").read_text() == "image"
        assert "fusion_v4" in out

    def test_keeps_a_run_the_volume_already_has(self, tmp_path):
        seed, cache = _seed(tmp_path), tmp_path / "cache"
        (cache / "runs" / "fusion_v4").mkdir(parents=True)
        (cache / "runs" / "fusion_v4" / "best.pt").write_text("retrained")

        _run(seed, cache)

        assert (cache / "runs" / "fusion_v4" / "best.pt").read_text() == "retrained"

    def test_adds_a_new_run_beside_the_others(self, tmp_path):
        seed, cache = _seed(tmp_path), tmp_path / "cache"
        (cache / "runs" / "mine").mkdir(parents=True)
        (cache / "runs" / "mine" / "best.pt").write_text("mine")

        _run(seed, cache)

        assert (cache / "runs" / "mine" / "best.pt").read_text() == "mine"
        assert (cache / "runs" / "fusion_v4" / "best.pt").exists()

    def test_a_second_start_changes_nothing(self, tmp_path):
        seed, cache = _seed(tmp_path), tmp_path / "cache"
        _run(seed, cache)

        assert _run(seed, cache) == ""

    def test_an_image_without_a_seed_is_fine(self, tmp_path):
        assert _run(tmp_path / "missing", tmp_path / "cache") == ""

    @pytest.mark.skipif(not RUNS, reason="this repository ships no model")
    @pytest.mark.parametrize("name", ["best.pt", "run.json"])
    def test_the_run_of_the_repository_is_complete(self, name):
        assert all((run / name).exists() for run in RUNS)
        assert not any((run / "dataset.json").exists() for run in RUNS)
