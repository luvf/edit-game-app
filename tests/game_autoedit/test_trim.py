"""A game that is part of a longer take is read cut to its span."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from game_autoedit.data.audio import extract_audio, probe_duration
from game_autoedit.data.catalog import LabeledGame
from game_autoedit.data.manifest import game_from_json, game_to_json
from game_autoedit.data.video import _input_args, read_frames

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="no ffmpeg")


def _clip(path: Path, seconds: int) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=64x36:rate=10:duration={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=16000:duration={seconds}",
            "-shortest",
            str(path),
        ],  # fmt: skip
        check=True,
        capture_output=True,
    )
    return path


class TestInputArgs:
    def test_a_single_file_is_cut_with_input_options(self, tmp_path):
        args = _input_args([Path("/a/long.mp4")], tmp_path / "l.txt", 5.0, 40.0)

        assert args[args.index("-ss") + 1] == "5.000"
        assert args[args.index("-to") + 1] == "40.000"
        assert args.index("-ss") < args.index("-i")

    def test_several_files_are_cut_by_the_concat_listing(self, tmp_path):
        listing = tmp_path / "l.txt"

        _input_args([Path("/a/one.mp4"), Path("/a/two.mp4")], listing, 5.0, 40.0)

        assert listing.read_text().splitlines() == [
            "file '/a/one.mp4'",
            "inpoint 5.000",
            "file '/a/two.mp4'",
            "outpoint 40.000",
        ]

    def test_a_whole_game_is_read_whole(self, tmp_path):
        args = _input_args([Path("/a/one.mp4")], tmp_path / "l.txt")

        assert "-ss" not in args
        assert "-to" not in args


@needs_ffmpeg
class TestRealCut:
    def test_the_audio_of_a_span_is_that_long(self, tmp_path):
        long = _clip(tmp_path / "long.mp4", 12)
        out = tmp_path / "game.wav"

        extract_audio([long], out, sample_rate=16000, trim_start=3.0, trim_end=9.0)

        assert probe_duration(out) == pytest.approx(6.0, abs=0.1)

    def test_the_span_runs_from_the_first_file_to_the_last(self, tmp_path):
        first = _clip(tmp_path / "one.mp4", 6)
        second = _clip(tmp_path / "two.mp4", 6)
        out = tmp_path / "game.wav"

        extract_audio(
            [first, second], out, sample_rate=16000, trim_start=2.0, trim_end=4.0
        )

        # 4 s left of the first file, 4 s of the second.
        assert probe_duration(out) == pytest.approx(8.0, abs=0.15)

    def test_the_pictures_of_a_span_are_as_many_as_its_seconds(self, tmp_path):
        long = _clip(tmp_path / "long.mp4", 12)

        count = sum(
            len(batch)
            for batch in read_frames(
                [long], rate=2, width=32, height=18, trim_start=3.0, trim_end=9.0
            )
        )

        assert count == pytest.approx(12, abs=1)


class TestManifest:
    def test_the_span_survives_the_record(self):
        game = LabeledGame(
            game_id=1,
            name="g",
            group="T",
            audio_sources=(Path("/a/one.mp4"),),
            fps=60.0,
            trim_start=12.5,
            trim_end=300.0,
        )

        back = game_from_json(game_to_json(game))

        assert (back.trim_start, back.trim_end) == (12.5, 300.0)

    def test_a_record_written_before_the_span_existed_reads_whole(self):
        data = game_to_json(
            LabeledGame(
                game_id=1,
                name="g",
                group="T",
                audio_sources=(Path("/a/one.mp4"),),
                fps=60.0,
            )
        )
        del data["trim_start"], data["trim_end"]

        back = game_from_json(data)

        assert (back.trim_start, back.trim_end) == (0.0, None)
