"""Tests for turning old false starts into their own cut item."""

from __future__ import annotations

from django.core.management import call_command

from core.models.cut import Cut
from core.utils.false_starts import convert

FPS = 60.0


def label(tc, text="", kind="False start"):
    return {
        "type": "Warning",
        "warning_type": kind,
        "text": text,
        "tc": tc,
        "length": 150,
    }


def point(start, seconds, side="nopoint"):
    return {"in": start, "out": start + round(seconds * FPS), "point": side}


class TestConvert:
    def test_merges_the_label_and_its_short_point(self):
        payload = {
            "points": [point(0, 30, "left"), point(6000, 1.5)],
            "overlays": [label(6000, "for Schatten")],
        }

        result = convert(payload, FPS)

        assert result.payload["points"] == [point(0, 30, "left")]
        assert result.payload["overlays"] == [
            {"type": "FalseStart", "tc": 6000, "text": "for Schatten"}
        ]

    def test_takes_the_point_start_as_its_timecode(self):
        payload = {"points": [point(6030, 1.5)], "overlays": [label(6000)]}

        result = convert(payload, FPS)

        assert result.payload["overlays"][0]["tc"] == 6030

    def test_any_case_of_the_label_counts(self):
        payload = {
            "points": [point(600, 2)],
            "overlays": [label(600, kind="false start")],
        }

        assert convert(payload, FPS).converted

    def test_a_point_of_five_seconds_or_more_is_a_real_point(self):
        payload = {"points": [point(600, 5)], "overlays": [label(600)]}

        result = convert(payload, FPS)

        assert result.converted == []
        assert result.payload is payload

    def test_a_point_out_of_the_window_is_not_taken(self):
        too_early = {"points": [point(600 - 61, 2)], "overlays": [label(600)]}
        too_late = {"points": [point(600 + 301, 2)], "overlays": [label(600)]}

        assert convert(too_early, FPS).unmatched
        assert convert(too_late, FPS).unmatched

    def test_the_window_bounds_are_included(self):
        early = {"points": [point(540, 2)], "overlays": [label(600)]}
        late = {"points": [point(900, 2)], "overlays": [label(600)]}

        assert convert(early, FPS).converted
        assert convert(late, FPS).converted

    def test_two_candidates_leave_the_label_alone(self):
        payload = {"points": [point(600, 1), point(700, 1)], "overlays": [label(600)]}

        result = convert(payload, FPS)

        assert result.ambiguous
        assert result.payload is payload

    def test_other_warnings_stay_where_they_are(self):
        replay = label(100, "Ignored false start", kind="Replay")
        payload = {
            "points": [point(600, 2)],
            "overlays": [replay, label(600), {"type": "SideSwitch", "tc": 900}],
        }

        overlays = convert(payload, FPS).payload["overlays"]

        assert overlays[0] == replay
        assert overlays[1]["type"] == "FalseStart"
        assert overlays[2] == {"type": "SideSwitch", "tc": 900}


class TestCommand:
    def _cut(self, game):
        cut = Cut.objects.create(game=game, name="c", type_cut="ML")
        cut.set_json(
            {
                "points": [
                    {"in": 0, "out": 1800, "point": "left"},
                    {"in": 6000, "out": 6090, "point": "nopoint"},
                ],
                "overlays": [label(6000, "for X")],
            }
        )
        return cut

    def test_previews_without_writing(self, game):
        cut = self._cut(game)
        before = cut.get_json()

        call_command("convert_false_starts")

        cut.refresh_from_db()
        assert cut.get_json() == before

    def test_applies_when_asked(self, game):
        cut = self._cut(game)

        call_command("convert_false_starts", apply=True)

        cut.refresh_from_db()
        payload = cut.get_json()
        assert len(payload["points"]) == 1
        assert payload["overlays"] == [
            {"type": "FalseStart", "tc": 6000, "text": "for X"}
        ]
