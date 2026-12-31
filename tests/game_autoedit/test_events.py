"""Tests for false starts and side switches: the probes, and the proposal."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from game_autoedit.data.catalog import LabeledGame
from game_autoedit.data.labels import MatchEvent, Segment, read_events
from game_autoedit.eval.events import carried_switches, event_overlays, switch_times
from game_autoedit.models.false_start import (
    READINGS,
    Curves,
    FalseStartSpec,
    split_false_starts,
    training_examples,
)
from game_autoedit.models.probe import LinearProbe, ProbeFit, Scorer, average_precision
from game_autoedit.models.side_switch import (
    SwitchSpec,
    choose_switches,
    labelled_pauses,
    match_format,
)

RATE = 10.0


def curves(seconds: float, *, starts=(), false_starts=()) -> Curves:
    """Curves of a game: real starts stay inside, false starts drop at once."""
    times = (np.arange(int(seconds * RATE)) + 0.5) / RATE
    inside = np.zeros_like(times)
    in_score = np.zeros_like(times)
    out_score = np.zeros_like(times)
    for start in starts:
        in_score[int(start * RATE)] = 0.9
        inside[int(start * RATE) : int((start + 30) * RATE)] = 0.95
    for start in false_starts:
        in_score[int(start * RATE)] = 0.6
        inside[int(start * RATE) : int((start + 1) * RATE)] = 0.7
        out_score[int((start + 1) * RATE)] = 0.8
    return Curves(times, {"in": in_score, "out": out_score, "inside": inside})


class Always:
    """A scorer that answers the same for every start."""

    def __init__(self, value: float) -> None:
        self.value = value

    def probability(self, readings: np.ndarray) -> float:
        _ = readings
        return self.value


class TestReadEvents:
    def test_keeps_the_match_events_in_seconds(self):
        overlays = [
            {"type": "SideSwitch", "tc": 600},
            {"type": "FalseStart", "tc": 120, "text": "x"},
            {"type": "Warning", "tc": 300, "warning_type": "Replay", "text": ""},
            {"type": "SetEnd", "tc": 900},
        ]

        assert read_events(overlays, fps=60) == [
            MatchEvent("false_start", 2.0),
            MatchEvent("replay", 5.0),
            MatchEvent("side_switch", 10.0),
            MatchEvent("set_end", 15.0),
        ]

    def test_a_replay_is_read_however_it_was_spelled_and_other_warnings_are_not(
        self,
    ):
        overlays = [
            {"type": "Warning", "tc": 60, "warning_type": "replay ", "text": ""},
            {"type": "Warning", "tc": 120, "warning_type": "Information"},
        ]

        assert read_events(overlays, fps=60) == [MatchEvent("replay", 1.0)]

    def test_skips_an_item_without_timecode(self):
        assert read_events([{"type": "SideSwitch"}], fps=60) == []


class TestCurves:
    def test_reads_as_many_values_as_readings(self):
        readings = curves(60, starts=[10]).readings(10)

        assert readings.shape == (len(READINGS),)

    def test_a_false_start_reads_differently_from_a_real_one(self):
        game = curves(120, starts=[10], false_starts=[60])

        real, false = game.readings(10), game.readings(60)

        # `inside` between 1.5 and 3.5 s: held after a real start, gone after a
        # false one; and an `out` peak right after the false start.
        assert real[2] > 0.9 > false[2]
        assert false[5] > real[5]


class TestTrainingExamples:
    def test_a_peak_shortly_before_a_label_is_a_false_start(self):
        game = LabeledGame(
            game_id=1,
            name="g",
            group="t",
            audio_sources=(Path("a.mp4"),),
            fps=60.0,
            points=(Segment(10, 40), Segment(70, 100)),
            events=(MatchEvent("false_start", 63.4),),
            reviewed=True,
        )
        prepared = SimpleNamespace(game=game, labels=game.labels())
        peaks = [10.0, 60.0, 70.0]

        examples = training_examples(
            [(prepared, curves(120, starts=[10, 70]), peaks)], FalseStartSpec()
        )

        assert examples.targets.tolist() == [0.0, 1.0, 0.0]
        assert examples.offsets[1] == pytest.approx(3.4)
        assert np.isnan(examples.offsets[0])

    def test_a_game_nobody_reviewed_teaches_nothing(self):
        game = LabeledGame(
            game_id=1,
            name="g",
            group="t",
            audio_sources=(Path("a.mp4"),),
            fps=60.0,
            points=(Segment(10, 40), Segment(70, 100)),
        )
        prepared = SimpleNamespace(game=game, labels=game.labels())

        examples = training_examples(
            [(prepared, curves(120, starts=[10, 70]), [10.0, 70.0])],
            FalseStartSpec(),
        )

        assert len(examples.targets) == 0


class TestSplitFalseStarts:
    SPEC = FalseStartSpec(offset=3.0)

    def test_a_false_start_glued_to_its_point_resumes_at_the_next_start(self):
        game = curves(200, starts=[50], false_starts=[10])

        split = split_false_starts(
            [Segment(10, 80)], [10.0, 50.0], game, Always(0.99), self.SPEC
        )

        assert split.false_starts == [13.0]
        assert split.segments[0].start == pytest.approx(50.05, abs=0.1)
        assert split.segments[0].end == 80

    def test_a_short_segment_on_a_false_start_goes(self):
        game = curves(200, false_starts=[10])

        split = split_false_starts(
            [Segment(10, 18), Segment(60, 90)], [10.0], game, Always(0.99), self.SPEC
        )

        assert split.false_starts == [13.0]
        assert split.segments == [Segment(60, 90)]

    def test_a_burst_the_decoder_threw_away_is_kept(self):
        game = curves(200, starts=[60], false_starts=[10])

        split = split_false_starts(
            [Segment(60, 90)], [10.0], game, Always(0.99), self.SPEC
        )

        assert split.false_starts == [13.0]
        assert split.segments == [Segment(60, 90)]

    def test_a_peak_in_the_middle_of_a_point_is_not_asked(self):
        game = curves(200, starts=[10])

        split = split_false_starts(
            [Segment(10, 40)], [25.0], game, Always(0.99), self.SPEC
        )

        assert split.false_starts == []

    def test_a_real_start_is_left_alone(self):
        game = curves(120, starts=[10])

        split = split_false_starts(
            [Segment(10, 40)], [10.0], game, Always(0.1), self.SPEC
        )

        assert split.false_starts == []
        assert split.segments == [Segment(10, 40)]

    def test_a_glued_one_without_a_restart_is_left_alone(self):
        game = curves(200, false_starts=[10])

        split = split_false_starts(
            [Segment(10, 80)], [10.0], game, Always(0.99), self.SPEC
        )

        assert split.false_starts == []
        assert split.segments == [Segment(10, 80)]


class TestProbe:
    def test_scorer_answers_like_the_probe(self):
        rng = np.random.default_rng(0)
        features = rng.normal(size=(200, 4)).astype(np.float32)
        targets = (features[:, 0] > 0.5).astype(np.float32)
        probe = LinearProbe(4, ProbeFit(epochs=200))
        probe.fit(features, targets)

        scorer = Scorer.from_json(Scorer.of(probe).to_json())

        expected = probe.probabilities(features[:5])
        actual = [scorer.probability(row) for row in features[:5]]
        assert actual == pytest.approx(expected.tolist(), abs=1e-4)

    def test_a_rare_class_is_still_learnt(self):
        rng = np.random.default_rng(1)
        features = rng.normal(size=(500, 2)).astype(np.float32)
        targets = (features[:, 0] > 2.0).astype(np.float32)
        probe = LinearProbe(2, ProbeFit(epochs=300))
        probe.fit(features, targets)

        assert average_precision(probe.probabilities(features), targets) > 0.8

    def test_average_precision_of_a_perfect_ranking_is_one(self):
        scores = np.array([0.9, 0.8, 0.1])

        assert average_precision(scores, np.array([1.0, 1.0, 0.0])) == 1.0


class TestSideSwitch:
    @pytest.mark.parametrize(
        ("condition", "name", "expected"),
        [
            ("1a10", "", (1, 10)),
            ("", "7105 Unicorsairs vs SpVgg 1a8", (1, 8)),
            ("3a5", "x 1a8", (3, 5)),
            ("1a10+2v", "", (1, 10)),
            ("", "mh vs bob", None),
        ],
    )
    def test_reads_the_match_format(self, condition, name, expected):
        assert match_format(condition, name) == expected

    def test_a_label_marks_the_pause_that_holds_it(self):
        segments = [Segment(0, 30), Segment(90, 120), Segment(250, 280)]

        assert labelled_pauses(segments, [180.0], margin=5).tolist() == [0.0, 1.0]

    def test_a_one_set_match_switches_once_at_most(self):
        chosen = choose_switches(np.array([0.7, 0.9, 0.2, 0.8]), (1, 10), 0.5)

        assert chosen == [1]

    def test_a_three_set_match_may_switch_three_times(self):
        chosen = choose_switches(np.array([0.7, 0.9, 0.2, 0.8]), (3, 5), 0.5)

        assert chosen == [0, 1, 3]

    def test_nothing_under_the_threshold_switches(self):
        assert choose_switches(np.array([0.3, 0.2]), (1, 10), 0.5) == []

    def test_a_pause_taken_by_a_replay_is_no_switch(self):
        chosen = choose_switches(np.array([0.7, 0.9, 0.2]), (1, 10), 0.5, excluded=[1])

        assert chosen == [0]

    def test_spec_round_trips(self):
        spec = SwitchSpec(threshold=0.7, axes=2, features=("log_gap", "gap_ratio"))

        assert SwitchSpec.from_json(spec.to_json()) == spec


class TestProposalEvents:
    def test_a_switch_sits_in_the_middle_of_its_pause(self):
        segments = [Segment(0, 30), Segment(90, 120)]

        assert switch_times(segments, [0]) == [60.0]

    def test_a_switch_moves_with_its_pause_on_a_re_decode(self):
        segments = [Segment(0, 30), Segment(100, 120)]
        overlays = [{"type": "SideSwitch", "tc": 3600}]

        assert carried_switches(overlays, segments, fps=60) == [65.0]

    def test_a_switch_a_point_now_covers_is_dropped(self):
        segments = [Segment(0, 80), Segment(100, 120)]
        overlays = [{"type": "SideSwitch", "tc": 3600}]

        assert carried_switches(overlays, segments, fps=60) == []

    def test_the_events_become_cut_items_in_order(self):
        assert event_overlays([10.0], [5.0], fps=60) == [
            {"type": "SideSwitch", "tc": 300},
            {"type": "FalseStart", "tc": 600, "text": ""},
        ]

    def test_false_start_spec_round_trips(self):
        spec = FalseStartSpec(threshold=0.8, offset=2.5, restart_search=(1.0, 9.0))

        assert FalseStartSpec.from_json(spec.to_json()) == spec
