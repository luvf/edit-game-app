"""A game that is only part of its rushes: cut to its start and end everywhere."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from django.urls import reverse
from model_bakery import baker

from core.models.cut import Cut
from core.models.game import Game
from core.models.render_queue.base import RenderQueueItemBase
from core.models.render_queue.ffmpeg import (
    RenderQueueItemFFMPEG,
    RenderQueueItemProxy,
)
from core.utils import media_probe
from core.utils.autoedit import game_entry
from core.utils.media_probe import MediaInfo
from core.utils.render_forecast import forecast
from game_autoedit.data.catalog import _rush_source
from jugger_video_manipulation.ffmpeg_utils import (
    FilterComplexBuilder,
    Trim,
    ffmpeg_command_builder,
    shift_points,
    trim_options,
    trimmed_frame_count,
)

VALID = {"format_name": "mov,mp4,m4a,3gp,3g2,mj2"}


def inputs(cmd: list[str]) -> list[list[str]]:
    """Return the options placed before each `-i`, input by input."""
    found, current = [], []
    for index, arg in enumerate(cmd[1:], start=1):
        if arg == "-i":
            found.append(current)
            current = []
        elif cmd[index - 1] != "-i":
            current.append(arg)
        if arg == "-filter_complex":
            break
    return found


class TestTrimOptions:
    def test_the_first_input_starts_late_and_the_last_stops_early(self):
        trim = Trim(start=100.0, end=40.0)

        assert trim_options(0, 3, trim) == ["-ss", "100.000000"]
        assert trim_options(1, 3, trim) == []
        assert trim_options(2, 3, trim) == ["-t", "40.000000"]

    def test_a_single_input_gets_a_length_from_its_start(self):
        assert trim_options(0, 1, Trim(start=100.0, end=160.0)) == [
            "-ss",
            "100.000000",
            "-t",
            "60.000000",
        ]

    def test_a_whole_game_is_not_cut(self):
        assert trim_options(0, 1, Trim()) == []
        assert Trim().is_whole
        assert not Trim(start=1.0).is_whole

    def test_frames_held_once_cut(self):
        assert trimmed_frame_count([600, 600], 60.0, Trim()) == 1200
        assert trimmed_frame_count([600, 600], 60.0, Trim(start=2.0, end=5.0)) == 780

    def test_points_move_to_the_rushes_timeline(self):
        points = [{"in": 10, "out": 20, "point": "left"}]

        assert shift_points(points, 120) == [{"in": 130, "out": 140, "point": "left"}]

    def test_the_builder_cuts_the_inputs(self, tmp_path):
        files = [tmp_path / "a.MP4", tmp_path / "b.MP4"]
        cmd = ffmpeg_command_builder(
            filter_complex=FilterComplexBuilder(2),
            input_files=files,
            output_file=tmp_path / "out.mp4",
            preset_args={"video": [], "audio": []},
            trim=Trim(start=30.0, end=45.0),
        )

        assert inputs(cmd) == [["-ss", "30.000000"], ["-t", "45.000000"]]

    def test_the_builder_without_trim_is_unchanged(self, tmp_path):
        cmd = ffmpeg_command_builder(
            filter_complex=FilterComplexBuilder(1),
            input_files=[tmp_path / "a.MP4"],
            output_file=tmp_path / "out.mp4",
            preset_args={"video": [], "audio": []},
        )

        assert "-ss" not in cmd
        assert "-t" not in cmd


@pytest.fixture()
def segment(game):
    """Return the fixture game as part of its rushes: from 100 s to 40 s."""
    game.source_start = 100.0
    game.source_end = 40.0
    game.save()
    return game


class TestGameSegment:
    def test_a_whole_game_reads_its_rushes_whole(self, game):
        assert game.rush_trim.is_whole
        assert game.trim_for(game.rush_files()).is_whole

    def test_the_rushes_are_cut_the_archive_is_not(self, segment, tmp_path):
        assert segment.trim_for(segment.rush_files()) == Trim(100.0, 40.0)
        assert segment.trim_for([tmp_path / "archive.mp4"]).is_whole

    def test_its_length_from_its_rushes(self, segment):
        assert segment.segment_duration([534.5, 534.5]) == pytest.approx(474.5)

        segment.files = ["GH010001.MP4"]
        segment.source_end = 400.0
        assert segment.segment_duration([534.5]) == pytest.approx(300.0)


@pytest.fixture()
def no_cuda(monkeypatch):
    """Encode on the processor, whatever the machine has."""
    monkeypatch.setattr(
        RenderQueueItemFFMPEG, "_is_cuda_available", staticmethod(lambda: False)
    )
    return False


class TestRenders:
    def test_a_proxy_from_the_rushes_is_cut_to_the_game(self, segment, no_cuda):
        item = baker.make("core.RenderQueueItemProxy", game=segment, preset="low")

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(
                RenderQueueItemProxy,
                "get_source_files",
                lambda self: self.game.rush_files(),
            )
            cmd = item.build_command(output_file=Path("/tmp/out.mp4"))

        assert inputs(cmd) == [["-ss", "100.000000"], ["-t", "40.000000"]]

    def test_an_archive_is_cut_to_the_game(self, segment, no_cuda, rush_files_factory):
        rush_files_factory(segment)
        item = baker.make("core.RenderQueueItemArchive", game=segment)

        cmd = item.build_command(output_file=Path("/tmp/out.mp4"))

        assert inputs(cmd) == [["-ss", "100.000000"], ["-t", "40.000000"]]

    def test_a_whole_game_archive_is_unchanged(self, game, no_cuda, rush_files_factory):
        rush_files_factory(game)
        item = baker.make("core.RenderQueueItemArchive", game=game)

        cmd = item.build_command(output_file=Path("/tmp/out.mp4"))

        assert inputs(cmd) == [[], []]

    def cut_item(self, game, monkeypatch, sources):
        monkeypatch.setattr(
            Game, "get_source_files", lambda self, force_rush=False: sources
        )
        monkeypatch.setattr(
            "core.models.render_queue.ffmpeg.get_fps", lambda video_file: 60.0
        )
        monkeypatch.setattr(
            "core.models.render_queue.ffmpeg.probe_frame_counts",
            lambda files: [32_000 for _ in files],
        )
        cut = Cut.objects.create(game=game, name="c", type_cut="MAN")
        cut.set_json({"points": [{"in": 60, "out": 600}], "overlays": []})
        return baker.make("core.RenderQueueItemCut", cut=cut, preset="medium")

    def test_a_cut_from_the_rushes_counts_from_the_game_start(
        self, segment, no_cuda, monkeypatch
    ):
        item = self.cut_item(segment, monkeypatch, segment.rush_files())

        cmd = item.build_command(output_file=Path("/tmp/out.mp4"))

        assert inputs(cmd)[0][:2] == ["-ss", "100.000000"]
        assert inputs(cmd)[1][:2] == ["-t", "40.000000"]

    def test_a_cut_from_the_archive_reads_it_whole(
        self, segment, no_cuda, monkeypatch, tmp_path
    ):
        item = self.cut_item(segment, monkeypatch, [tmp_path / "archive.mp4"])

        cmd = item.build_command(output_file=Path("/tmp/out.mp4"))

        assert inputs(cmd) == [[]]

    def test_the_tail_stops_at_the_game_end(self, segment, monkeypatch):
        item = self.cut_item(segment, monkeypatch, segment.rush_files())
        # The game holds 32 000 - 6 000 + 2 400 frames at 60 fps; its last
        # point ends 100 frames before that.
        points = [{"in": 0, "out": 28_300, "point": "left"}]

        timing = item._timing(points, 60.0, segment.rush_files(), {}, segment.rush_trim)

        assert timing.tail_frames == 100


class TestValidation:
    def test_a_picture_that_stops_before_the_sound_is_refused(self):
        errors = RenderQueueItemFFMPEG()._validation_errors(
            {
                "format": {**VALID, "duration": "3612.7"},
                "streams": [
                    {"codec_type": "video", "duration": "1018.3"},
                    {"codec_type": "audio", "duration": "3612.7"},
                ],
            }
        )

        assert any("1018.3 s of picture" in error for error in errors)

    def test_matching_streams_pass(self):
        errors = RenderQueueItemFFMPEG()._validation_errors(
            {
                "format": {**VALID, "duration": "60.0"},
                "streams": [
                    {"codec_type": "video", "duration": "60.0"},
                    {"codec_type": "audio", "duration": "60.02"},
                ],
            }
        )

        assert errors == []

    def test_an_archive_shorter_than_the_game_is_refused(
        self, segment, monkeypatch, rush_files_factory
    ):
        rush_files_factory(segment)
        monkeypatch.setattr(
            media_probe,
            "media_info",
            lambda paths: [MediaInfo(534.5, 1080, 59.94) for _ in paths],
        )
        item = baker.make("core.RenderQueueItemArchive", game=segment)
        metadata = {
            "format": {**VALID, "duration": "400.0"},
            "streams": [
                {"codec_type": "video", "duration": "400.0"},
                {"codec_type": "audio", "duration": "400.0"},
            ],
        }

        errors = item._validation_errors(metadata)

        assert any("for a game of 474.5 s" in error for error in errors)

    def test_an_archive_as_long_as_the_game_passes(
        self, segment, monkeypatch, rush_files_factory
    ):
        rush_files_factory(segment)
        monkeypatch.setattr(
            media_probe,
            "media_info",
            lambda paths: [MediaInfo(534.5, 1080, 59.94) for _ in paths],
        )
        item = baker.make("core.RenderQueueItemArchive", game=segment)
        metadata = {
            "format": {**VALID, "duration": "474.5"},
            "streams": [
                {"codec_type": "video", "duration": "474.5"},
                {"codec_type": "audio", "duration": "474.5"},
            ],
        }

        assert item._validation_errors(metadata) == []


def test_the_forecast_counts_only_the_game(segment, monkeypatch):
    cache = {
        str(path): {"duration": 534.5, "height": 1080, "fps": 59.94}
        for path in segment.rush_files()
    }
    cache_file = media_probe._cache_path()
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(cache))
    item = baker.make(
        "core.RenderQueueItemArchive",
        game=segment,
        status=RenderQueueItemBase.Status.WAITING,
    )

    # Rounded to the second, against 1 069 s for both rushes whole.
    assert forecast()["jobs"][item.pk]["footage"] == pytest.approx(474.5, abs=1)


def test_the_auto_edit_needs_the_archive_of_a_segment(segment, rush_files_factory):
    rush_files_factory(segment)

    source = _rush_source(game_entry(segment))

    assert source.path is None
    assert "archive" in (source.reason or "")


def test_the_auto_edit_still_reads_the_rushes_of_a_whole_game(game, rush_files_factory):
    rush_files_factory(game)

    assert _rush_source(game_entry(game)).path is not None


class TestCreateGame:
    def create(self, api_client, tournament, **bounds):
        return api_client.post(
            reverse("tournament-create-game", args=[tournament.pk]),
            {"name": "g", "files": ["GX011167.MP4"], **bounds},
            format="json",
        )

    def test_two_games_of_one_take(self, api_client, tournament):
        first = self.create(api_client, tournament, source_start=0, source_end=1800)
        second = self.create(api_client, tournament, source_start=2400, source_end=4200)

        assert first.status_code == 201
        assert second.status_code == 201
        assert Game.objects.count() == 2
        assert second.json()["source_start"] == 2400.0

    def test_the_same_game_twice_is_one_game(self, api_client, tournament):
        self.create(api_client, tournament, source_start=10, source_end=20)
        again = self.create(api_client, tournament, source_start=10, source_end=20)

        assert again.status_code == 200
        assert Game.objects.count() == 1

    @pytest.mark.parametrize(
        "bounds", [{"source_start": -1}, {"source_start": 50, "source_end": 40}]
    )
    def test_impossible_bounds_are_refused(self, api_client, tournament, bounds):
        assert self.create(api_client, tournament, **bounds).status_code == 400

    def test_a_game_cannot_end_before_it_starts(self, api_client, game):
        game.files = ["GH010001.MP4"]
        game.save()

        response = api_client.patch(
            reverse("game-detail", args=[game.pk]),
            {"source_start": 100, "source_end": 50},
            format="json",
        )

        assert response.status_code == 400
