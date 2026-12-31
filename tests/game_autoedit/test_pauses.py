"""The pause probes: what a pause reads, which pause an event belongs to."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from game_autoedit.data.catalog import LabeledGame
from game_autoedit.data.labels import MatchEvent, Segment
from game_autoedit.encoders.motion import FEATURES as MOTION_FEATURES
from game_autoedit.eval.events import carried_replays, event_overlays
from game_autoedit.models import replay
from game_autoedit.models.cues import Projection, projected_curve, source_store
from game_autoedit.models.false_start import Curves, FalseStartSpec
from game_autoedit.models.pauses import feature_names, pause_features, pause_of
from game_autoedit.models.probe import ProbeFit, cheapest_threshold, out_of_fold


class FakeStore:
    """One cache: a fixed array at a fixed rate."""

    def __init__(self, encoder: str, array: np.ndarray, rate: float) -> None:
        self.encoder = encoder
        self.array = array
        self.rate = rate
        self.dim = array.shape[1]

    def load(self, game_id: int) -> np.ndarray:
        _ = game_id
        return self.array


class FakeFused:
    """Several caches side by side, as a `FusedStore` names them."""

    def __init__(self, **parts: FakeStore) -> None:
        self.keys = tuple(parts)
        self.stores = tuple(parts.values())


SEGMENTS = [Segment(0, 30), Segment(40, 70), Segment(200, 230)]


def motion(seconds: float, crossing: tuple[float, float]) -> FakeStore:
    """A flow cache where the centre band moves sideways during `crossing`."""
    rate = 10.0
    flow = np.zeros((int(seconds * rate), len(MOTION_FEATURES)), np.float32)
    first, last = (int(t * rate) for t in crossing)
    flow[first:last, MOTION_FEATURES.index("centre_dx")] = -2.0
    return FakeStore("motion_archive", flow, rate)


class TestPauseOf:
    def test_a_mark_in_a_pause_is_that_pause(self):
        assert pause_of(SEGMENTS, 100.0) == 1

    def test_a_mark_at_the_end_of_a_point_is_the_pause_after_it(self):
        assert pause_of(SEGMENTS, 68.0) == 1

    def test_a_mark_in_the_last_point_has_no_pause(self):
        assert pause_of(SEGMENTS, 215.0) is None


class TestPauseFeatures:
    def test_one_row_per_pause_and_the_crossing_shows(self):
        store = FakeFused(motion_archive=motion(240, crossing=(80, 180)))

        rows = pause_features(store, 1, SEGMENTS, None)

        assert rows.shape == (2, len(feature_names(0)))
        names = feature_names(0)
        crossing = names.index("centre_crossing")
        assert rows[1, crossing] > rows[0, crossing] == 0.0
        # The long pause reads longer.
        assert rows[1, names.index("log_gap")] > rows[0, names.index("log_gap")]

    def test_a_pause_knows_where_it_falls_in_the_game(self):
        rows = pause_features(FakeFused(), 1, SEGMENTS, None)
        names = feature_names(0)

        played = rows[:, names.index("game_fraction")]
        assert played.tolist() == pytest.approx([1 / 3, 2 / 3])
        assert rows[:, names.index("half_distance")].tolist() == pytest.approx(
            [1 / 6, 1 / 6]
        )

    def test_whisper_adds_its_axes(self):
        whisper = FakeStore(
            "whisper", np.random.default_rng(0).normal(size=(3000, 6)), 12.5
        )
        store = FakeFused(whisper=whisper)
        projection = Projection.fit(whisper.array, 2)

        rows = pause_features(store, 1, SEGMENTS, projection)

        assert rows.shape == (2, len(feature_names(2)))

    def test_without_a_pause_there_is_nothing_to_read(self):
        assert pause_features(FakeFused(), 1, SEGMENTS[:1], None) is None


class TestCues:
    def test_finds_a_cache_in_a_fused_store(self):
        whisper = FakeStore("whisper", np.zeros((1, 2)), 12.5)
        store = FakeFused(
            eat_ms=FakeStore("eat_ms", np.zeros((1, 2)), 12.5), whisper=whisper
        )

        assert source_store(store, "whisper") is whisper
        assert source_store(store, "motion") is None

    def test_the_first_axis_follows_the_widest_spread(self):
        rng = np.random.default_rng(1)
        rows = np.stack([rng.normal(scale=5, size=500), rng.normal(size=500)], axis=1)

        projection = Projection.fit(rows, 1)

        assert abs(projection.components[0, 0]) > 0.99
        assert Projection.from_json(projection.to_json()).axes == 1

    def test_the_curve_takes_each_instant_s_step(self):
        whisper = FakeStore("whisper", np.arange(10, dtype=np.float32)[:, None], 1.0)
        projection = Projection(np.zeros(1, np.float32), np.ones((1, 1), np.float32))

        curve = projected_curve(whisper, 1, projection, np.array([0.5, 3.5, 99.0]))

        assert curve[:, 0].tolist() == [0.0, 3.0, 9.0]


class TestFalseStartWhisper:
    def test_reads_the_axes_after_the_peak(self):
        times = (np.arange(200) + 0.5) / 10
        zeros = np.zeros_like(times)
        heard = np.zeros((200, 2), np.float32)
        heard[110:160, 0] = 1.0
        curves = Curves(times, {"in": zeros, "out": zeros, "inside": zeros}, heard)
        spec = FalseStartSpec(axes=2)

        readings = curves.readings(10.0, spec)

        assert readings[-2] > 0.5
        assert readings[-1] == 0.0

    def test_an_older_proposal_without_whisper_reads_zeros(self):
        times = (np.arange(200) + 0.5) / 10
        zeros = np.zeros_like(times)
        curves = Curves(times, {"in": zeros, "out": zeros, "inside": zeros})

        assert curves.readings(10.0, FalseStartSpec(axes=3))[-3:].tolist() == [0, 0, 0]

    def test_spec_round_trips_without_its_axes(self):
        spec = FalseStartSpec(
            axes=2, tuned=True, projection=Projection(np.zeros(2), np.eye(2))
        )

        payload = spec.to_json()

        assert "projection" not in payload
        assert FalseStartSpec.from_json(payload) == spec


class TestReplay:
    def game(self, *, reviewed: bool) -> SimpleNamespace:
        game = LabeledGame(
            game_id=1,
            name="g",
            group="t",
            audio_sources=(Path("a.mp4"),),
            fps=50.0,
            points=tuple(SEGMENTS),
            events=(MatchEvent("replay", 69.0),),
            reviewed=reviewed,
        )
        return SimpleNamespace(game=game, labels=game.labels())

    def test_the_replay_marks_the_pause_after_the_point_called_back(self):
        examples = replay.training_examples(
            FakeFused(), [self.game(reviewed=True)], replay.ReplaySpec()
        )

        assert examples.targets.tolist() == [0.0, 1.0]

    def test_a_game_nobody_reviewed_teaches_nothing(self):
        examples = replay.training_examples(
            FakeFused(), [self.game(reviewed=False)], replay.ReplaySpec()
        )

        assert len(examples.targets) == 0

    def test_every_pause_above_the_threshold_is_a_replay(self):
        assert replay.choose_replays(np.array([0.2, 0.7, 0.9]), 0.5) == [1, 2]

    def test_a_replay_becomes_a_warning_the_editor_knows(self):
        assert event_overlays([], [], fps=50, replays=[2.0]) == [
            {
                "type": "Warning",
                "warning_type": "Replay",
                "text": "",
                "tc": 100,
                "length": 300,
            }
        ]

    def test_a_replay_moves_with_its_pause_on_a_re_decode(self):
        overlays = [{"type": "Warning", "warning_type": "Replay", "tc": 5000}]

        assert carried_replays(overlays, SEGMENTS, fps=50) == [135.0]

    def test_spec_round_trips(self):
        spec = replay.ReplaySpec(threshold=0.3, features=("log_gap",))

        assert replay.ReplaySpec.from_json(spec.to_json()) == spec


class TestThreshold:
    def test_keeps_what_costs_least(self):
        scores = np.array([0.9, 0.8, 0.6, 0.3, 0.1])
        targets = np.array([1.0, 1.0, 0.0, 1.0, 0.0])

        # Keeping the first two misses one; going down to the third positive
        # adds a false alarm for the hit: a tie, the stricter wins.
        assert cheapest_threshold(scores, targets) == pytest.approx(0.7)

    def test_without_a_positive_there_is_no_threshold(self):
        assert cheapest_threshold(np.array([0.5]), np.array([0.0])) is None

    def test_a_game_is_scored_by_a_probe_that_never_saw_it(self):
        rng = np.random.default_rng(2)
        features = rng.normal(size=(400, 2)).astype(np.float32)
        targets = (features[:, 0] > 1.0).astype(np.float32)
        owners = np.repeat(np.arange(20), 20)

        scores = out_of_fold(features, targets, owners, ProbeFit(epochs=100))

        assert scores.shape == (400,)
        assert scores[targets == 1].mean() > scores[targets == 0].mean()


class TestLoadProbe:
    def test_an_older_switch_probe_reading_the_score_is_left_out(self, tmp_path):
        import torch

        from game_autoedit.models.probe import LinearProbe
        from game_autoedit.runs import SIDE_SWITCH_FILE, load_event_probe

        LinearProbe(4).save(
            tmp_path / SIDE_SWITCH_FILE, {"spec": {"neighbours": 3, "threshold": 0.5}}
        )

        assert load_event_probe(tmp_path, SIDE_SWITCH_FILE, torch.device("cpu")) is None

    def test_a_replay_probe_comes_back_with_its_axes(self, tmp_path):
        import torch

        from game_autoedit.models.probe import LinearProbe
        from game_autoedit.runs import REPLAY_FILE, load_event_probe

        projection = Projection(np.zeros(3, np.float32), np.eye(2, 3, dtype=np.float32))
        spec = replay.ReplaySpec(axes=2, features=feature_names(2))
        LinearProbe(len(feature_names(2))).save(
            tmp_path / REPLAY_FILE,
            {"spec": spec.to_json(), "projection": projection.to_json()},
        )

        _, loaded = load_event_probe(tmp_path, REPLAY_FILE, torch.device("cpu"))

        assert loaded == spec
        assert loaded.projection.axes == 2
