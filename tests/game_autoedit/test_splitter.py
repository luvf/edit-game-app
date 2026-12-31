"""Tests for the game splitter: features, model, proposals, reading a take."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from game_autoedit import splitter
from game_autoedit.splitter import (
    STEP,
    Splitter,
    TrainingDay,
    propose,
    read_take,
    sample_times,
    train,
    window_stats,
)


def test_window_stats_mean_and_spread():
    values = np.array([[0.0], [2.0], [4.0]])

    stats = window_stats(values, 3)

    assert stats[1].tolist() == pytest.approx([2.0, np.sqrt(8 / 3)])
    assert stats[0].tolist() == pytest.approx([1.0, 1.0])


def test_samples_run_across_chapters():
    samples = sample_times([12.0, 9.0])

    # Every 5 s over 21 s: 0, 5, 10 in the first file, 15, 20 in the second
    # (at 3 and 8 s into it).
    assert samples == [(0, 0.0), (0, 5.0), (0, 10.0), (1, 3.0), (1, 8.0)]


def test_a_sample_too_close_to_its_file_end_is_skipped():
    assert sample_times([10.05]) == [(0, 0.0), (0, 5.0)]


class TestPropose:
    def probabilities(self, *runs):
        """Samples inside (1) or outside (0) a game, `(value, seconds)` runs."""
        return np.concatenate([np.full(int(s / STEP), v, float) for v, s in runs])

    def test_two_games(self):
        p = self.probabilities((0, 300), (1, 1200), (0, 600), (1, 900), (0, 60))

        games = propose(p)

        assert [(g.start, g.end) for g in games] == [(300, 1500), (2100, 3000)]
        assert games[0].confidence == pytest.approx(1.0)

    def test_a_short_dip_does_not_split_a_game(self):
        p = self.probabilities((1, 900), (0, 45), (1, 900))

        assert [(g.start, g.end) for g in propose(p)] == [(0, 1845)]

    def test_too_short_to_be_a_game(self):
        assert propose(self.probabilities((0, 100), (1, 120), (0, 100))) == []


def synthetic_day(group, seed):
    """A day where play is the bright, moving half: easy to learn."""
    rng = np.random.default_rng(seed)
    n = 400
    labels = np.zeros(n, np.int8)
    labels[100:300] = 1
    cls = rng.normal(0, 1, (n, 768)).astype(np.float32)
    cls[labels == 1, :20] += 4
    motion = rng.normal(0, 0.1, (n, 14)).astype(np.float32)
    motion[labels == 1, 3] += 1
    labels[95:100] = -1
    return TrainingDay(group=group, cls=cls, motion=motion, labels=labels)


def test_a_trained_splitter_finds_the_game_and_survives_a_save(tmp_path):
    days = [synthetic_day(f"t{i}", i) for i in range(4)]

    model = train(days)
    model.save(tmp_path / "model.joblib")
    loaded = Splitter.load(tmp_path / "model.joblib")

    p = loaded.probabilities(days[0].cls, days[0].motion)
    assert p[150:250].mean() > 0.9
    assert p[:80].mean() < 0.1
    assert loaded.trained_on["days"] == 4


class FakeEncoder:
    """DINOv2 stand-in: the embedding is the frame's mean brightness."""

    def encode_frames(self, frames):
        return np.repeat(frames.mean(axis=(1, 2, 3))[:, None], 3072, axis=1)


def test_reading_a_take_fills_an_unreadable_sample(monkeypatch):
    def fake_pair(path, at):
        if at == 5.0:
            return None
        frame = np.full((252, 448, 3), int(at), np.uint8)
        return np.stack([frame, frame])

    monkeypatch.setattr(splitter, "read_pair", fake_pair)
    seen = []

    samples = read_take(
        [Path("a.MP4")], [20.0], FakeEncoder(), progress=lambda d, t: seen.append(d)
    )

    assert samples.cls[:, 0].tolist() == [0.0, 0.0, 10.0, 15.0]
    assert samples.missing == 1
    assert seen[-1] == 4
