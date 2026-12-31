"""Tests for a game's files: listing, uploading rushes, sources, deletion."""

from __future__ import annotations

from pathlib import Path

from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from core.models.disk_check import TournamentFile
from core.models.media import VideoMetadata
from core.models.render_queue.base import RenderQueueItemBase
from core.models.render_queue.ffmpeg import RenderQueueItemProxy
from core.models.video import VideoFile


def record_rushes(game, rush_files_factory) -> list[Path]:
    """Write the game's rushes and record them, as a disk check would."""
    paths = rush_files_factory(game)
    for path in paths:
        TournamentFile.objects.create(
            tournament=game.tournament,
            path=str(path),
            size=path.stat().st_size,
            seen_at=timezone.now(),
        )
    return paths


class TestListing:
    def test_lists_every_kind_from_the_recorded_state(
        self, api_client, archived_game, rush_files_factory, render_factory
    ):
        record_rushes(archived_game, rush_files_factory)
        render_factory(archived_game, "high")

        data = api_client.get(reverse("game-files", args=[archived_game.pk])).json()

        assert [r["name"] for r in data["rushes"]] == ["GH010001.MP4", "GH020001.MP4"]
        assert all(r["on_disk"] and r["url"] for r in data["rushes"])
        assert [a["quality"] for a in data["archive"]] == ["archive"]
        assert [r["quality"] for r in data["renders"]] == ["high"]
        # Rushes go once archived; the archive stays while the rushes are
        # there, but can go too.
        assert all(not r["blocked"] for r in data["rushes"])
        assert not data["archive"][0]["blocked"]

    def test_unrecorded_rushes_are_absent_without_looking_at_the_disk(
        self, api_client, game, rush_files_factory
    ):
        rush_files_factory(game)  # on disk, but no check has seen them

        data = api_client.get(reverse("game-files", args=[game.pk])).json()

        assert [r["on_disk"] for r in data["rushes"]] == [False, False]


class TestDeleteRush:
    def test_refused_without_an_archive(self, api_client, game, rush_files_factory):
        paths = record_rushes(game, rush_files_factory)

        response = api_client.post(
            reverse("game-delete-rush", args=[game.pk]), {"id": "GH010001.MP4"}
        )

        assert response.status_code == 409
        assert "archive" in response.json()["detail"]
        assert paths[0].exists()

    def test_deleted_once_archived(self, api_client, archived_game, rush_files_factory):
        paths = record_rushes(archived_game, rush_files_factory)

        response = api_client.post(
            reverse("game-delete-rush", args=[archived_game.pk]),
            {"id": "GH010001.MP4"},
        )

        assert response.status_code == 200
        assert not paths[0].exists()
        assert not TournamentFile.objects.filter(path=str(paths[0])).exists()
        archived_game.refresh_from_db()
        assert archived_game.files == ["GH010001.MP4", "GH020001.MP4"]

    def test_refused_while_another_game_needs_it(
        self, api_client, archived_game, rush_files_factory
    ):
        paths = record_rushes(archived_game, rush_files_factory)
        baker.make(
            "core.Game",
            tournament=archived_game.tournament,
            files=["GH010001.MP4"],
            name="autre",
        )

        response = api_client.post(
            reverse("game-delete-rush", args=[archived_game.pk]),
            {"id": "GH010001.MP4"},
        )

        assert response.status_code == 409
        assert "autre" in response.json()["detail"]
        assert paths[0].exists()

    def test_refused_while_a_render_is_queued(
        self, api_client, archived_game, rush_files_factory
    ):
        record_rushes(archived_game, rush_files_factory)
        baker.make(
            RenderQueueItemProxy,
            game=archived_game,
            status=RenderQueueItemBase.Status.WAITING,
        )

        response = api_client.post(
            reverse("game-delete-rush", args=[archived_game.pk]),
            {"id": "GH010001.MP4"},
        )

        assert response.status_code == 409


class TestDeleteArchive:
    def test_refused_without_the_rushes(self, api_client, archived_game):
        archive = archived_game.archive_video.files.get()

        response = api_client.post(
            reverse("game-delete-archive", args=[archived_game.pk]),
            {"id": archive.pk},
        )

        assert response.status_code == 409
        assert Path(archive.path).exists()

    def test_deleted_while_the_rushes_are_there(
        self, api_client, archived_game, rush_files_factory
    ):
        record_rushes(archived_game, rush_files_factory)
        archive = archived_game.archive_video.files.get()

        response = api_client.post(
            reverse("game-delete-archive", args=[archived_game.pk]),
            {"id": archive.pk},
        )

        assert response.status_code == 200
        assert not Path(archive.path).exists()
        assert not VideoFile.objects.filter(pk=archive.pk).exists()

    def test_refused_when_shared(self, api_client, archived_game, rush_files_factory):
        record_rushes(archived_game, rush_files_factory)
        baker.make(
            "core.Game",
            tournament=archived_game.tournament,
            archive_video=archived_game.archive_video,
            files=[],
        )
        archive = archived_game.archive_video.files.get()

        response = api_client.post(
            reverse("game-delete-archive", args=[archived_game.pk]),
            {"id": archive.pk},
        )

        assert response.status_code == 409


class TestDeleteRenderAndProxy:
    def test_render_deleted(self, api_client, game, render_factory):
        _, paths = render_factory(game, "high", "low")
        high = VideoFile.objects.get(path=str(paths["high"]))

        response = api_client.post(
            reverse("game-delete-render", args=[game.pk]), {"id": high.pk}
        )

        assert response.status_code == 200
        assert not paths["high"].exists()
        assert paths["low"].exists()
        assert [r["quality"] for r in response.json()["renders"]] == ["low"]

    def test_a_file_of_another_game_is_refused(
        self, api_client, game, tournament, render_factory
    ):
        other = baker.make("core.Game", tournament=tournament, files=[])
        _, paths = render_factory(other, "high")
        high = VideoFile.objects.get(path=str(paths["high"]))

        response = api_client.post(
            reverse("game-delete-render", args=[game.pk]), {"id": high.pk}
        )

        assert response.status_code == 409
        assert paths["high"].exists()

    def test_a_render_cannot_be_deleted_as_a_proxy(
        self, api_client, game, render_factory
    ):
        _, paths = render_factory(game, "high")
        high = VideoFile.objects.get(path=str(paths["high"]))

        response = api_client.post(
            reverse("game-delete-proxy", args=[game.pk]), {"id": high.pk}
        )

        assert response.status_code == 409
        assert paths["high"].exists()


class TestSetSources:
    def test_reorders_and_adds_recorded_rushes(
        self, api_client, game, rush_files_factory, tournament
    ):
        record_rushes(game, rush_files_factory)
        extra = Path(tournament.media_path) / "rushs" / "GH030001.MP4"
        extra.write_bytes(b"x")
        TournamentFile.objects.create(
            tournament=tournament, path=str(extra), size=1, seen_at=timezone.now()
        )

        response = api_client.post(
            reverse("game-set-sources", args=[game.pk]),
            {"files": ["GH030001.MP4", "GH010001.MP4"]},
            format="json",
        )

        assert response.status_code == 200
        game.refresh_from_db()
        assert game.files == ["GH030001.MP4", "GH010001.MP4"]

    def test_unknown_files_are_refused(self, api_client, game):
        response = api_client.post(
            reverse("game-set-sources", args=[game.pk]),
            {"files": ["NOPE.MP4"]},
            format="json",
        )

        assert response.status_code == 400
        game.refresh_from_db()
        assert game.files == ["GH010001.MP4", "GH020001.MP4"]


class TestCleanYoutubeRenders:
    """The 4K masters already on YouTube go; the others stay."""

    def clean(self, api_client, game):
        return api_client.post(reverse("game-clean-youtube-renders", args=[game.pk]))

    def upload_of(self, video, **kwargs):
        metadata = VideoMetadata.objects.filter(video=video).first() or baker.make(
            "core.VideoMetadata", video=video
        )
        return baker.make(
            "core.RenderQueueItemYouTubeUpload",
            video_metadata=metadata,
            channel=baker.make("core.YTChannel"),
            **kwargs,
        )

    def test_an_uploaded_master_is_deleted_and_the_other_renders_stay(
        self, api_client, game, render_factory
    ):
        video, paths = render_factory(game, "youtube", "high_av1")
        self.upload_of(
            video, status="DONE", yt_video=baker.make("core.YTVideo", video_id="abc")
        )

        answer = self.clean(api_client, game)

        assert answer.status_code == 200
        assert answer.json() == {"deleted": 1, "freed": 3, "kept": 0}
        assert not paths["youtube"].exists()
        assert paths["high_av1"].exists()
        assert not VideoFile.objects.filter(quality="youtube").exists()
        assert VideoFile.objects.filter(quality="high_av1").exists()

    def test_a_master_not_uploaded_yet_is_kept(self, api_client, game, render_factory):
        _, paths = render_factory(game, "youtube")

        answer = self.clean(api_client, game)

        assert answer.json() == {"deleted": 0, "freed": 0, "kept": 1}
        assert paths["youtube"].exists()

    def test_a_master_waiting_for_its_upload_is_kept(
        self, api_client, game, render_factory
    ):
        video, paths = render_factory(game, "youtube")
        # Uploaded once, and uploaded again: the second still needs the file.
        self.upload_of(
            video, status="DONE", yt_video=baker.make("core.YTVideo", video_id="abc")
        )
        self.upload_of(video, status="WAITING")

        answer = self.clean(api_client, game)

        assert answer.json()["kept"] == 1
        assert paths["youtube"].exists()

    def test_a_game_with_no_master_has_nothing_to_clean(self, api_client, game):
        assert self.clean(api_client, game).json() == {
            "deleted": 0,
            "freed": 0,
            "kept": 0,
        }
