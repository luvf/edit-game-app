"""Tests for the picture caches: their names, and the motion read from frames."""

from __future__ import annotations

import numpy as np
import pytest

from game_autoedit.encoders.base import EncoderSpec, is_video_key, spec_for_key
from game_autoedit.encoders.motion import DIM, FEATURES, MotionReader

pytest.importorskip("cv2")


class TestCacheNames:
    @pytest.mark.parametrize(
        ("key", "spec"),
        [
            ("ast_ms", EncoderSpec(name="ast", stereo=True)),
            ("ast", EncoderSpec(name="ast", stereo=False)),
            ("dinov2", EncoderSpec(name="dinov2")),
            ("dinov2_archive", EncoderSpec(name="dinov2", tag="archive")),
            ("motion_archive", EncoderSpec(name="motion", tag="archive")),
            ("eat_ms", EncoderSpec(name="eat", stereo=True)),
            ("whisper", EncoderSpec(name="whisper", stereo=False)),
        ],
    )
    def test_a_cache_name_gives_back_its_encoder(self, key, spec):
        assert spec_for_key(key) == spec
        assert spec_for_key(key).cache_key == key

    def test_the_picture_caches_are_told_from_the_sound_ones(self):
        assert is_video_key("dinov2_archive")
        assert is_video_key("motion_archive")
        assert not is_video_key("ast_ms")


def _frames(shift_per_frame: int, count: int = 4) -> np.ndarray:
    """Frames of a textured square sliding right by `shift_per_frame` pixels."""
    rng = np.random.default_rng(0)
    patch = rng.integers(0, 255, (60, 60, 3), dtype=np.uint8)
    frames = np.zeros((count, 252, 448, 3), dtype=np.uint8)
    for index in range(count):
        left = 40 + index * shift_per_frame
        frames[index, 100:160, left : left + 60] = patch
    return frames


class TestMotion:
    def test_one_row_per_frame(self):
        motion = MotionReader(rate=10.0).read(_frames(8))

        assert motion.shape == (4, DIM)
        assert len(FEATURES) == DIM

    def test_the_first_frame_of_the_game_reads_as_still(self):
        motion = MotionReader(rate=10.0).read(_frames(8))

        assert not motion[0].any()

    def test_a_still_picture_does_not_move(self):
        motion = MotionReader(rate=10.0).read(_frames(0))

        assert np.abs(motion[1:].astype(float)).max() < 0.05

    def test_something_moving_right_in_the_left_band(self):
        motion = MotionReader(rate=10.0).read(_frames(8)).astype(float)
        speed = FEATURES.index("left_speed")
        dx = FEATURES.index("left_dx")
        still = FEATURES.index("right_speed")

        assert motion[1:, speed].min() > motion[1:, still].max()
        assert (motion[1:, dx] > 0).all()

    def test_carries_the_previous_frame_across_batches(self):
        frames = _frames(8)
        reader = MotionReader(rate=10.0)

        split = np.concatenate([reader.read(frames[:2]), reader.read(frames[2:])])

        np.testing.assert_array_equal(split, MotionReader(rate=10.0).read(frames))


class TestMotionScales:
    def test_three_lags_give_three_blocks_and_the_first_is_the_old_reading(
        self,
    ) -> None:
        frames = _frames(2, count=14)
        old = MotionReader(rate=10.0).read(frames).astype(float)
        wide = MotionReader(rate=10.0, lags=(1, 5, 10)).read(frames).astype(float)
        assert wide.shape == (14, 3 * old.shape[1])
        np.testing.assert_allclose(wide[:, : old.shape[1]], old, atol=1e-3)
        # Nothing ten frames back before the eleventh frame.
        assert not wide[:10, -old.shape[1] :].any()

    def test_a_split_read_matches_a_whole_one(self) -> None:
        frames = _frames(2, count=14)
        reader = MotionReader(rate=10.0, lags=(1, 5, 10))
        split = np.concatenate([reader.read(frames[:6]), reader.read(frames[6:])])
        whole = MotionReader(rate=10.0, lags=(1, 5, 10)).read(frames)
        np.testing.assert_array_equal(split, whole)
