"""Tests for game_autoedit.data.labels."""

from __future__ import annotations

import pytest

from game_autoedit.data.labels import (
    MERGE_GAP_SECONDS,
    MIN_SEGMENT_SECONDS,
    Segment,
    check_labels,
    has_points,
    read_points,
)

FPS = 60000 / 1001


def frames(seconds):
    return int(round(seconds * FPS))


def load(points, duration=None):
    """Read a cut's points as the catalog does, then check them."""
    segments, warnings = read_points(points, FPS)
    return check_labels(segments, game_id=1, warnings=warnings, duration=duration)


class TestReadPoints:
    def test_converts_frames_to_seconds(self):
        segments, warnings = read_points([{"in": frames(10), "out": frames(40)}], FPS)

        assert segments[0].start == pytest.approx(10.0, abs=0.01)
        assert segments[0].end == pytest.approx(40.0, abs=0.01)
        assert warnings == []

    def test_keeps_the_side(self):
        segments, _ = read_points([{"in": 0, "out": 600, "point": "left"}], FPS)

        assert segments[0].point == "left"

    def test_a_point_with_no_side_is_nopoint(self):
        segments, _ = read_points([{"in": 0, "out": 600, "point": None}], FPS)

        assert segments[0].point == "nopoint"

    def test_reports_a_malformed_point(self):
        segments, warnings = read_points([{"in": "abc", "out": frames(40)}], FPS)

        assert segments == []
        assert any("unreadable" in warning for warning in warnings)

    def test_judges_nothing_else(self):
        # Inverted and overlapping points pass: checking is `check_labels`'s job.
        segments, warnings = read_points([{"in": frames(40), "out": frames(10)}], FPS)

        assert len(segments) == 1
        assert warnings == []


class TestCheckLabels:
    def test_converts_frames_to_seconds(self):
        labels = load([{"in": frames(10), "out": frames(40)}])

        assert len(labels.segments) == 1
        assert labels.segments[0].start == pytest.approx(10.0, abs=0.01)
        assert labels.segments[0].end == pytest.approx(40.0, abs=0.01)

    def test_sorts_out_of_order_points(self):
        labels = load(
            [
                {"in": frames(100), "out": frames(140)},
                {"in": frames(10), "out": frames(50)},
            ]
        )

        assert labels.ins == sorted(labels.ins)

    def test_drops_inverted_segment(self):
        labels = load([{"in": frames(40), "out": frames(10)}])

        assert labels.segments == []
        assert any("reversed" in warning for warning in labels.warnings)

    def test_drops_overlapping_segment(self):
        labels = load(
            [
                {"in": frames(10), "out": frames(60)},
                {"in": frames(30), "out": frames(90)},
            ]
        )

        assert len(labels.segments) == 1
        assert any("overlap" in warning for warning in labels.warnings)

    def test_merges_segments_closer_than_the_gap_threshold(self):
        gap = MERGE_GAP_SECONDS / 2
        labels = load(
            [
                {"in": frames(10), "out": frames(40)},
                {"in": frames(40 + gap), "out": frames(80)},
            ]
        )

        assert len(labels.segments) == 1
        assert labels.segments[0].end == pytest.approx(80.0, abs=0.01)

    def test_drops_segments_shorter_than_the_minimum(self):
        short = MIN_SEGMENT_SECONDS / 2
        labels = load([{"in": frames(10), "out": frames(10 + short)}])

        assert labels.segments == []

    def test_clips_segment_running_past_the_media(self):
        labels = load([{"in": frames(10), "out": frames(120)}], duration=100.0)

        assert labels.segments[0].end == pytest.approx(100.0)
        assert any("cut at the end" in warning for warning in labels.warnings)

    def test_drops_segment_starting_past_the_media(self):
        labels = load([{"in": frames(200), "out": frames(240)}], duration=100.0)

        assert labels.segments == []

    def test_keeps_the_warnings_found_upstream(self):
        labels = load([{"in": "abc", "out": frames(40)}])

        assert labels.segments == []
        assert any("unreadable" in warning for warning in labels.warnings)

    def test_takes_segments_in_seconds(self):
        labels = check_labels([Segment(10.0, 40.0, "right")], game_id=7)

        assert labels.game_id == 7
        assert labels.segments == [Segment(10.0, 40.0, "right")]

    def test_reports_gaps_and_kept_time(self):
        labels = load(
            [
                {"in": frames(10), "out": frames(40)},
                {"in": frames(100), "out": frames(130)},
            ]
        )

        assert labels.kept_seconds == pytest.approx(60.0, abs=0.05)
        assert labels.gaps() == pytest.approx([60.0], abs=0.05)


class TestHasPoints:
    def test_true_for_a_real_cut(self):
        assert has_points([{"in": 0, "out": 60}]) is True

    def test_false_for_an_empty_cut(self):
        assert has_points([]) is False

    def test_false_for_points_missing_a_boundary(self):
        assert has_points([{"in": 0}, "not a point"]) is False
