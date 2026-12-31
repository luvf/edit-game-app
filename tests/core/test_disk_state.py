"""Tests for the recorded disk state of video files, and the pass keeping it."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from django.core.management import call_command
from django.urls import reverse
from model_bakery import baker

from core.models import video as video_module
from core.models.disk_check import DiskCheck, TournamentFile
from core.models.video import VideoFile
from core.utils import disk_check
from core.utils.disk_check import root_of, run_disk_check, run_startup_check


def _file(video, path, quality=VideoFile.Quality.LOW):
    return baker.make("core.VideoFile", video=video, quality=quality, path=str(path))


@pytest.fixture()
def video(game):
    video = baker.make("core.Video")
    game.video_proxy = video
    game.save(update_fields=["video_proxy"])
    return video


@pytest.fixture()
def _no_disk(monkeypatch):
    """Make any look at a video file's disk fail the test."""

    def _looked(*args, **kwargs):
        raise AssertionError("the disk was looked at")

    monkeypatch.setattr(video_module, "file_size", _looked)
    monkeypatch.setattr(video_module, "file_exists", _looked)


class TestRecordedOnSave:
    def test_a_new_file_records_whether_it_is_there(self, video, tmp_path):
        there = tmp_path / "there.mp4"
        there.write_bytes(b"12345")

        present = _file(video, there)
        absent = _file(video, tmp_path / "absent.mp4", VideoFile.Quality.HIGH)

        assert (present.on_disk, present.size) == (True, 5)
        assert present.checked_at is not None
        assert absent.on_disk is False

    def test_a_save_that_leaves_the_path_does_not_look(
        self, video, tmp_path, monkeypatch
    ):
        video_file = _file(video, tmp_path / "x.mp4")

        def _looked(*args, **kwargs):
            raise AssertionError("looked")

        monkeypatch.setattr(video_module, "file_size", _looked)
        video_file.fps = 50
        video_file.save(update_fields=["fps"])

    def test_a_render_delivered_is_recorded(self, video, tmp_path):
        path = tmp_path / "render.mp4"
        video_file = _file(video, path)
        assert video_file.on_disk is False

        path.write_bytes(b"render")
        VideoFile.record_written(path)

        video_file.refresh_from_db()
        assert (video_file.on_disk, video_file.size) == (True, 6)

    def test_a_check_records_a_file_gone(self, video, tmp_path):
        path = tmp_path / "gone.mp4"
        path.write_bytes(b"x")
        video_file = _file(video, path)
        path.unlink()

        outcome, _ = video_file.check_file()

        video_file.refresh_from_db()
        assert outcome == VideoFile.FileCheck.MISSING
        assert video_file.on_disk is False


class TestPagesTrustTheRecord:
    @pytest.mark.usefixtures("_no_disk")
    def test_the_url_follows_the_record_not_the_disk(self, video, tmp_path):
        video_file = VideoFile(video=video, path=str(tmp_path / "a.mp4"))

        video_file.on_disk = False
        assert video_file.url == ""
        video_file.on_disk = True
        assert video_file.url.endswith("/a.mp4")

    def test_the_api_lists_files_without_looking_at_the_disk(
        self, api_client, game, video, tmp_path, monkeypatch
    ):
        there = tmp_path / "there.mp4"
        there.write_bytes(b"x")
        _file(video, there)
        _file(video, tmp_path / "absent.mp4", VideoFile.Quality.HIGH)
        cut = baker.make("core.Cut", game=game)
        render = baker.make("core.Video")
        cut.rendered_video = render
        cut.save(update_fields=["rendered_video"])
        youtube = tmp_path / "yt.mp4"
        youtube.write_bytes(b"x")
        _file(render, youtube, VideoFile.Quality.YOUTUBE)
        _file(render, tmp_path / "high.mp4", VideoFile.Quality.HIGH)

        def _looked(*args, **kwargs):
            raise AssertionError("the disk was looked at")

        monkeypatch.setattr(video_module, "file_size", _looked)
        monkeypatch.setattr(video_module, "file_exists", _looked)
        files = api_client.get(reverse("video-detail", args=[video.pk])).json()["files"]
        game_row = api_client.get(reverse("game-detail", args=[game.pk])).json()
        api_client.get(reverse("game-list")).json()
        api_client.get(reverse("cut-list")).json()

        assert list(files) == ["low"]
        assert game_row["renders"] == {"low": 0, "medium": 0, "high": 0, "youtube": 1}
        assert game_row["high_renders"] == 0
        assert game_row["youtube_render"] is True


class TestRootOf:
    @pytest.mark.parametrize(
        ("path", "root"),
        [
            ("/mnt/jugger/tournois/x/rushs/a.mp4", "/mnt/jugger"),
            ("/home/luca/medias/a.mp4", "/home"),
        ],
    )
    def test_the_drive_of_a_path(self, path, root):
        assert root_of(path) == root


class TestDiskCheck:
    def test_it_records_what_is_there_and_what_changed(self, video, tmp_path):
        kept = tmp_path / "kept.mp4"
        kept.write_bytes(b"x")
        back = tmp_path / "back.mp4"
        gone = tmp_path / "gone.mp4"
        gone.write_bytes(b"x")
        files = [
            _file(video, kept),
            _file(video, back, VideoFile.Quality.MEDIUM),
            _file(video, gone, VideoFile.Quality.HIGH),
        ]
        back.write_bytes(b"xyz")
        gone.unlink()

        check = run_disk_check()

        assert (check.checked, check.present, check.missing) == (3, 2, 1)
        assert (check.appeared, check.disappeared, check.skipped) == (1, 1, 0)
        assert check.finished_at is not None
        states = {
            f.path: (f.on_disk, f.size)
            for f in VideoFile.objects.filter(pk__in=[f.pk for f in files])
        }
        assert states[str(back)] == (True, 3)
        assert states[str(gone)] == (False, 1)  # the size it had is kept

    def test_a_drive_that_does_not_answer_is_left_as_it_was(
        self, video, tmp_path, monkeypatch
    ):
        path = tmp_path / "a.mp4"
        path.write_bytes(b"x")
        video_file = _file(video, path)
        path.unlink()
        monkeypatch.setattr(disk_check, "root_answers", lambda root: False)

        check = run_disk_check()

        video_file.refresh_from_db()
        assert video_file.on_disk is True
        assert check.skipped == 1
        assert "not answering" in check.unreachable

    def test_a_drive_losing_most_of_its_files_at_once_is_left(
        self, video, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(disk_check, "MASS_LOSS_MIN", 2)
        paths = [tmp_path / f"{i}.mp4" for i in range(3)]
        for path, quality in zip(paths, ["low", "medium", "high"], strict=True):
            path.write_bytes(b"x")
            _file(video, path, quality)
        for path in paths[:2]:
            path.unlink()

        check = run_disk_check()

        assert VideoFile.objects.filter(on_disk=True).count() == 3
        assert check.skipped == 3
        assert "at once" in check.unreachable

    def test_files_that_do_not_answer_are_skipped(self, video, tmp_path, monkeypatch):
        stuck = tmp_path / "stuck.mp4"
        fine = tmp_path / "fine.mp4"
        fine.write_bytes(b"x")
        _file(video, stuck)
        _file(video, fine, VideoFile.Quality.HIGH)
        never = threading.Event()
        real = disk_check.file_size

        def _size(path):
            if Path(path) == stuck:
                never.wait(5)
            return real(path)

        monkeypatch.setattr(disk_check, "file_size", _size)
        monkeypatch.setattr(disk_check, "TIMEOUT", 0.5)

        check = run_disk_check()
        never.set()

        assert (check.checked, check.skipped) == (1, 1)
        assert "without an answer" in check.unreachable

    def test_only_one_pass_at_a_time(self, video):
        baker.make(
            DiskCheck,
            trigger=DiskCheck.Trigger.DAILY,
            started_at=disk_check.timezone.now(),
            finished_at=None,
        )

        assert run_disk_check() is None

    def test_a_start_runs_a_pass_only_after_a_week_without(self, video):
        assert run_startup_check("123-456") is not None
        assert run_startup_check("789-1") is None

        DiskCheck.objects.update(
            started_at=disk_check.timezone.now() - timedelta(days=8)
        )

        assert run_startup_check("789-1") is not None

    @pytest.mark.parametrize(
        ("now", "slot"),
        [
            # Saturday noon, Paris: that night.
            ("2026-11-28 11:00", "2026-11-29 02:00"),
            # Sunday 3 a.m. sharp: the next week.
            ("2026-11-29 02:00", "2026-12-06 02:00"),
            # Sunday 2 a.m. before the spring change: 3 a.m. summer time.
            ("2027-03-28 00:30", "2027-03-28 01:00"),
            # Summer time on Wednesday, winter time on Sunday.
            ("2026-10-21 10:00", "2026-10-25 02:00"),
        ],
    )
    def test_the_weekly_pass_is_in_the_night_to_sunday(self, now, slot):
        def utc(text):
            return datetime.fromisoformat(text).replace(tzinfo=UTC)

        found = disk_check.next_weekly(utc(now))

        assert found == utc(slot)
        assert (
            found.astimezone(disk_check.WEEKLY_ZONE).weekday(),
            found.astimezone(disk_check.WEEKLY_ZONE).hour,
        ) == (6, 3)

    def test_a_pass_run_the_day_before_stands_for_the_weekly(self, video):
        check = run_disk_check()

        assert (
            disk_check.run_weekly_check(check.started_at + timedelta(hours=20)) is None
        )
        assert (
            disk_check.run_weekly_check(check.started_at + timedelta(days=2))
            is not None
        )
        assert DiskCheck.objects.first().trigger == DiskCheck.Trigger.WEEKLY

    def test_the_command_reports_the_pass(self, video, tmp_path, capsys):
        path = tmp_path / "a.mp4"
        path.write_bytes(b"x")
        _file(video, path)

        call_command("check_files_on_disk")

        out = capsys.readouterr().out
        assert "1 file(s) checked" in out
        assert DiskCheck.objects.get().trigger == DiskCheck.Trigger.COMMAND


class TestTournamentFolders:
    @pytest.fixture()
    def folder(self, tournament):
        folder = tournament.media_path
        (folder / "rushs" / "GX011179.MP4").write_bytes(b"r" * 100)
        (folder / "photos").mkdir()
        (folder / "photos" / "team.jpg").write_bytes(b"j" * 7)
        return folder

    @staticmethod
    def _recorded(tournament):
        return dict(
            TournamentFile.objects.filter(tournament=tournament).values_list(
                "path", "size"
            )
        )

    def test_every_file_of_the_folder_is_recorded(self, tournament, folder):
        check = run_disk_check()

        assert self._recorded(tournament) == {
            str(folder / "rushs" / "GX011179.MP4"): 100,
            str(folder / "photos" / "team.jpg"): 7,
        }
        assert (check.folders, check.folder_files) == (1, 2)

    def test_the_next_pass_follows_what_changed(self, tournament, folder):
        run_disk_check()
        (folder / "photos" / "team.jpg").unlink()
        (folder / "rushs" / "GX011179.MP4").write_bytes(b"r" * 300)

        run_disk_check()

        assert self._recorded(tournament) == {
            str(folder / "rushs" / "GX011179.MP4"): 300
        }

    def test_a_folder_that_cannot_be_read_keeps_what_it_had(
        self, tournament, folder, monkeypatch
    ):
        run_disk_check()

        def _refused(folder):
            raise PermissionError("refused")

        monkeypatch.setattr(disk_check, "walk_folder", _refused)
        (folder / "photos" / "team.jpg").unlink()
        check = run_disk_check()

        assert len(self._recorded(tournament)) == 2
        assert "unreadable" in check.unreachable

    def test_a_drive_that_does_not_answer_keeps_its_folders(
        self, tournament, folder, monkeypatch
    ):
        run_disk_check()
        monkeypatch.setattr(disk_check, "root_answers", lambda root: False)

        check = run_disk_check()

        assert len(self._recorded(tournament)) == 2
        assert "its disk is not answering" in check.unreachable

    def test_a_folder_losing_most_of_its_files_at_once_is_left(
        self, tournament, folder, monkeypatch
    ):
        monkeypatch.setattr(disk_check, "MASS_LOSS_MIN", 2)
        run_disk_check()
        (folder / "photos" / "team.jpg").unlink()
        (folder / "rushs" / "GX011179.MP4").unlink()

        check = run_disk_check()

        assert len(self._recorded(tournament)) == 2
        assert "at once" in check.unreachable

    def test_the_room_taken_is_read_without_the_disk(
        self, api_client, game, folder, monkeypatch
    ):
        (folder / "rushs" / "GH010001.MP4").write_bytes(b"r" * 1000)
        run_disk_check()

        def _looked(*args, **kwargs):
            raise AssertionError("the disk was looked at")

        monkeypatch.setattr(Path, "stat", _looked)
        monkeypatch.setattr(disk_check.os, "scandir", _looked)
        by_game = api_client.get(reverse("game-storage")).json()
        by_tournament = api_client.get(reverse("tournament-storage")).json()

        assert by_game[str(game.pk)]["bytes"]["original"] == 1000
        assert by_tournament[str(game.tournament.pk)]["bytes"] == {
            "original": 1000,
            "archive": 0,
            "proxy": 0,
            "render": 0,
            "other": 107,  # the rush no game lists, and the photo
        }
