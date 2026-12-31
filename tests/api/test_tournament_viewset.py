"""Tests for the /api/tournaments/ endpoints."""

from __future__ import annotations

import pytest
from django.urls import reverse
from django.utils.text import slugify
from model_bakery import baker
from PIL import Image

from core.models.media import VideoMetadata
from core.models.render_queue.ffmpeg import RenderQueueItemArchive
from core.models.tournament import Tournament
from core.models.video import VideoFile
from core.utils.disk_check import run_disk_check


class TestCreate:
    def test_creates_tournament(self, api_client, db):
        payload = {
            "name": "My Tournament",
            "short_name": "MT",
            "date": "2024-01-01",
            "tournament_dir": "my-tournament",
        }

        response = api_client.post(reverse("tournament-list"), payload)

        assert response.status_code == 201
        tournament = Tournament.objects.get(name="My Tournament")
        assert tournament.slug == slugify("My Tournament")
        assert tournament.tournament_dir == "my-tournament"

    def test_missing_required_field_returns_400(self, api_client, db):
        response = api_client.post(reverse("tournament-list"), {"name": "Incomplete"})
        assert response.status_code == 400


class TestArchiveAllGames:
    def test_queues_one_archive_render_per_game(self, api_client, game):
        other = baker.make("core.Game", tournament=game.tournament, files=[])

        response = api_client.post(
            reverse("tournament-archive-all-games", args=[game.tournament.pk])
        )

        assert response.status_code == 200
        assert response.data["preset"] == RenderQueueItemArchive.DEFAULT_PRESET
        assert response.data["skipped"] == []
        assert len(response.data["queued"]) == 2
        assert set(
            RenderQueueItemArchive.objects.values_list("game_id", flat=True)
        ) == {game.pk, other.pk}

    def test_skips_games_that_already_have_a_pending_archive(self, api_client, game):
        baker.make("core.Game", tournament=game.tournament, files=[])
        baker.make(
            "core.RenderQueueItemArchive",
            game=game,
            preset=RenderQueueItemArchive.DEFAULT_PRESET,
            status=RenderQueueItemArchive.Status.WAITING,
        )

        response = api_client.post(
            reverse("tournament-archive-all-games", args=[game.tournament.pk])
        )

        assert response.status_code == 200
        assert response.data["skipped"] == [game.pk]
        assert len(response.data["queued"]) == 1

    def test_force_queues_even_when_an_archive_exists(
        self, api_client, game, rush_files_factory
    ):
        rush_files_factory(game)
        baker.make(
            "core.RenderQueueItemArchive",
            game=game,
            preset=RenderQueueItemArchive.DEFAULT_PRESET,
            status=RenderQueueItemArchive.Status.WAITING,
        )

        response = api_client.post(
            reverse("tournament-archive-all-games", args=[game.tournament.pk]),
            {"force": True},
        )

        assert response.status_code == 200
        assert response.data["skipped"] == []
        assert RenderQueueItemArchive.objects.filter(game=game).count() == 2

    def test_ignores_games_of_other_tournaments(self, api_client, game):
        stranger = baker.make("core.Game", files=[])

        api_client.post(
            reverse("tournament-archive-all-games", args=[game.tournament.pk])
        )

        assert not RenderQueueItemArchive.objects.filter(game=stranger).exists()


class TestGames:
    def test_returns_games_for_tournament(self, api_client, game):
        response = api_client.get(
            reverse("tournament-games", args=[game.tournament.pk])
        )

        assert response.status_code == 200
        assert len(response.data) == 1
        assert response.data[0]["name"] == game.name

    def test_counts_the_high_quality_renders_on_disk(self, api_client, game, tmp_path):
        def render(quality, *, on_disk=True):
            cut = baker.make("core.Cut", game=game, type_cut="MAN")
            cut.rendered_video = baker.make("core.Video", name=f"cut{cut.pk}")
            cut.save(update_fields=["rendered_video"])
            path = tmp_path / f"cut{cut.pk}_{quality}.mp4"
            if on_disk:
                path.write_bytes(b"mp4")
            VideoFile.objects.create(
                video=cut.rendered_video, quality=quality, path=str(path)
            )

        render("high")
        render("high_av1")
        render("medium")
        # Queued or failed: the row exists, the file does not.
        render("high", on_disk=False)

        response = api_client.get(
            reverse("tournament-games", args=[game.tournament.pk])
        )

        assert response.data[0]["high_renders"] == 2
        assert response.data[0]["youtube_render"] is False

    def test_tells_a_youtube_render_on_disk(self, api_client, game, tmp_path):
        def render(quality, *, on_disk=True):
            cut = baker.make("core.Cut", game=game, type_cut="MAN")
            cut.rendered_video = baker.make("core.Video", name=f"cut{cut.pk}")
            cut.save(update_fields=["rendered_video"])
            path = tmp_path / f"cut{cut.pk}_{quality}.mp4"
            if on_disk:
                path.write_bytes(b"mp4")
            VideoFile.objects.create(
                video=cut.rendered_video, quality=quality, path=str(path)
            )

        render("youtube", on_disk=False)
        url = reverse("tournament-games", args=[game.tournament.pk])
        assert api_client.get(url).data[0]["youtube_render"] is False

        render("youtube")
        assert api_client.get(url).data[0]["youtube_render"] is True


class TestSyncVideos:
    @pytest.fixture(autouse=True)
    def _no_media_io(self, monkeypatch):
        monkeypatch.setattr("core.models.media.get_chapters", lambda video_file: [])
        monkeypatch.setattr(
            "core.models.media.get_frame", lambda path, tc: Image.new("RGB", (20, 10))
        )
        monkeypatch.setattr(
            "core.models.media.generate_miniature",
            lambda **kwargs: Image.new("RGB", (20, 10)),
        )

    @staticmethod
    def _put_proxy_on_disk(game, tmp_path):
        game.video_proxy = baker.make("core.Video", name=f"proxy{game.pk}")
        game.save(update_fields=["video_proxy"])
        path = tmp_path / f"proxy{game.pk}_low.mp4"
        path.write_bytes(b"mp4")
        VideoFile.objects.create(video=game.video_proxy, quality="low", path=str(path))

    @staticmethod
    def _put_youtube_render_on_disk(game, tmp_path, *, on_disk=True):
        video = baker.make("core.Video", name=f"render{game.pk}")
        baker.make("core.Cut", game=game, rendered_video=video)
        path = tmp_path / f"render{game.pk}_youtube.mp4"
        if on_disk:
            path.write_bytes(b"mp4")
        VideoFile.objects.create(video=video, quality="youtube", path=str(path))

    @staticmethod
    def _sync(api_client, tournament):
        return api_client.post(reverse("tournament-sync-videos", args=[tournament.pk]))

    def test_creates_the_metadata_of_a_game_with_a_youtube_render(
        self, api_client, game, tmp_path
    ):
        self._put_youtube_render_on_disk(game, tmp_path)

        response = self._sync(api_client, game.tournament)

        assert response.status_code == 200
        assert response.data["created"] == [game.name]
        game.refresh_from_db()
        vm = game.video_metadata
        assert (vm.team1, vm.team2) == (game.team1, game.team2)
        assert vm.miniature_image is not None

    def test_finds_a_render_copied_after_the_tournament_moved(
        self, api_client, game, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(VideoFile, "probe_fps", staticmethod(lambda path: 25.0))
        self._put_youtube_render_on_disk(game, tmp_path, on_disk=False)
        render = VideoFile.objects.get(video__cut__game=game)
        copied = render.expected_path()
        copied.parent.mkdir(parents=True, exist_ok=True)
        copied.write_bytes(b"mp4")

        response = self._sync(api_client, game.tournament)

        assert response.data["created"] == [game.name]
        render.refresh_from_db()
        assert render.path == str(copied)

    def test_does_not_duplicate_on_a_second_sync(self, api_client, game, tmp_path):
        self._put_youtube_render_on_disk(game, tmp_path)

        self._sync(api_client, game.tournament)
        response = self._sync(api_client, game.tournament)

        assert response.data["created"] == []
        assert VideoMetadata.objects.count() == 1

    def test_skips_games_without_youtube_render_or_teams(
        self, api_client, game, tournament, team1, team2, tmp_path
    ):
        # A proxy does give a picture, but it is not the published video.
        self._put_proxy_on_disk(game, tmp_path)
        render_not_done = baker.make(
            "core.Game", tournament=tournament, team1=team1, team2=team2, files=[]
        )
        self._put_youtube_render_on_disk(render_not_done, tmp_path, on_disk=False)
        no_teams = baker.make(
            "core.Game", tournament=tournament, team1=None, team2=None, files=[]
        )
        self._put_youtube_render_on_disk(no_teams, tmp_path)

        response = self._sync(api_client, tournament)

        assert response.data["created"] == []
        assert response.data["skipped"] == [
            {"game": game.name, "reason": "no youtube or high render"},
            {"game": render_not_done.name, "reason": "no youtube or high render"},
            {"game": no_teams.name, "reason": "teams not set"},
        ]
        assert not VideoMetadata.objects.exists()

    def test_the_metadata_publishes_the_render(self, api_client, game, tmp_path):
        self._put_youtube_render_on_disk(game, tmp_path)

        self._sync(api_client, game.tournament)

        game.refresh_from_db()
        assert game.video_metadata.video == game.publishable_render()

    def test_a_high_render_is_enough(self, api_client, game, render_factory):
        render, _ = render_factory(game, "medium", "high_av1")

        response = self._sync(api_client, game.tournament)

        assert response.data["created"] == [game.name]
        game.refresh_from_db()
        assert game.video_metadata.video == render

    def test_gives_its_render_to_a_metadata_made_without_one(
        self, api_client, game, tmp_path
    ):
        legacy = VideoMetadata(
            name=game.name,
            tournament=game.tournament,
            team1=game.team1,
            team2=game.team2,
        )
        legacy.save()
        game.video_metadata = legacy
        game.save(update_fields=["video_metadata"])
        self._put_youtube_render_on_disk(game, tmp_path)

        response = self._sync(api_client, game.tournament)

        assert response.data["created"] == []
        assert response.data["attached"] == [game.name]
        legacy.refresh_from_db()
        assert legacy.video == game.publishable_render()
        assert [video["pk"] for video in response.data["videos"]] == [legacy.pk]

    def test_adopts_an_orphan_of_the_same_name(self, api_client, game, tmp_path):
        self._put_youtube_render_on_disk(game, tmp_path)
        orphan = VideoMetadata(
            name=game.name,
            tournament=game.tournament,
            team1=game.team1,
            team2=game.team2,
        )
        orphan.save()

        response = self._sync(api_client, game.tournament)

        assert response.data["created"] == []
        game.refresh_from_db()
        assert game.video_metadata == orphan
        orphan.refresh_from_db()
        assert orphan.video == game.publishable_render()

    def test_leaves_other_orphans_alone(self, api_client, game, tournament):
        orphan = VideoMetadata(
            name="old_render.mp4",
            tournament=tournament,
            team1=game.team1,
            team2=game.team2,
        )
        orphan.save()

        response = self._sync(api_client, tournament)

        assert response.status_code == 200
        assert VideoMetadata.objects.filter(pk=orphan.pk, game__isnull=True).exists()
        [listed] = response.data["videos"]
        assert (listed["pk"], listed["source_quality"]) == (orphan.pk, None)

    def test_lists_every_metadata_and_says_which_have_a_render(
        self, api_client, game, tournament, team1, team2, tmp_path
    ):
        self._put_youtube_render_on_disk(game, tmp_path)
        proxy_only = baker.make(
            "core.Game", tournament=tournament, team1=team1, team2=team2, files=[]
        )
        self._put_proxy_on_disk(proxy_only, tmp_path)
        self._sync(api_client, tournament)
        # A metadata created before a render was required: listed, without a render.
        legacy = VideoMetadata(
            name=proxy_only.name, tournament=tournament, team1=team1, team2=team2
        )
        legacy.save()
        proxy_only.video_metadata = legacy
        proxy_only.save(update_fields=["video_metadata"])

        response = api_client.get(reverse("tournament-videos", args=[tournament.pk]))

        assert response.status_code == 200
        game.refresh_from_db()
        sources = {video["pk"]: video["source_quality"] for video in response.data}
        assert sources == {game.video_metadata.pk: "youtube", legacy.pk: None}


class TestStorage:
    def test_adds_its_games_and_the_rest_of_its_folder(self, api_client, game):
        from core.models.cut import Cut

        folder = game.tournament.media_path
        rush = folder / "rushs" / "GH010001.MP4"
        rush.write_bytes(b"r" * 1000)
        # A rush no game lists, and a zip: the rest of the folder.
        (folder / "rushs" / "GH099999.MP4").write_bytes(b"x" * 30)
        (folder / "transfer.zip").write_bytes(b"z" * 7)
        cut = Cut.objects.create(game=game, name="c1", type_cut="MAN")
        cut.ensure_video()
        render = folder / "generated_rendered" / "render.mp4"
        render.parent.mkdir()
        render.write_bytes(b"c" * 10)
        baker.make(
            "core.VideoFile", video=cut.rendered_video, quality="high", path=str(render)
        )
        run_disk_check()

        response = api_client.get(reverse("tournament-storage"))

        assert response.status_code == 200
        assert response.json()[str(game.tournament.pk)] == {
            "bytes": {
                "original": 1000,
                "archive": 0,
                "proxy": 0,
                "render": 10,
                "other": 37,
            }
        }

    def test_a_missing_folder_takes_no_room(self, api_client, db):
        tournament = baker.make("core.Tournament", tournament_dir="nowhere")
        run_disk_check()

        response = api_client.get(reverse("tournament-storage"))

        assert response.json()[str(tournament.pk)]["bytes"]["other"] == 0


class TestGamesCount:
    def test_the_list_says_how_many_games_each_tournament_has(self, api_client, db):
        tournament = baker.make("core.Tournament")
        baker.make("core.Game", tournament=tournament, files=[], _quantity=3)
        empty = baker.make("core.Tournament")

        response = api_client.get(reverse("tournament-list"), {"limit": 100})

        rows = response.json()
        rows = rows.get("results", rows) if isinstance(rows, dict) else rows
        counts = {row["pk"]: row["games_count"] for row in rows}
        assert counts[tournament.pk] == 3
        assert counts[empty.pk] == 0

    def test_one_tournament_counts_its_games_too(self, api_client, db):
        tournament = baker.make("core.Tournament")
        baker.make("core.Game", tournament=tournament, files=[], _quantity=2)

        response = api_client.get(reverse("tournament-detail", args=[tournament.pk]))

        assert response.json()["games_count"] == 2


class TestSourceFiles:
    def test_the_rushes_come_in_shooting_order(self, api_client, tournament):
        rushs = tournament.media_path / "rushs"
        rushs.mkdir(parents=True, exist_ok=True)
        for name in ("GX021180.MP4", "C0001.MP4", "GX011180.MP4", "GX011179.MP4"):
            (rushs / name).write_bytes(b"x")
        (rushs / "notes.txt").write_bytes(b"x")

        response = api_client.get(
            reverse("tournament-source-files", args=[tournament.pk])
        )

        assert response.json() == [
            "GX011179.MP4",
            "GX011180.MP4",
            "GX021180.MP4",
            "C0001.MP4",
        ]

    def test_no_rush_folder_lists_nothing(self, api_client, tournament):
        missing = baker.make(
            "core.Tournament",
            tournament_dir="nowhere",
        )

        response = api_client.get(reverse("tournament-source-files", args=[missing.pk]))

        assert response.json() == []


class TestVideosCarryTheirRows:
    """A tournament's list gives each line's teams and miniature itself."""

    def test_teams_and_miniature_come_with_the_list(
        self, api_client, tournament, team1, team2, django_assert_max_num_queries
    ):
        miniature = baker.make("core.TmpImage", image="tmp/m.jpeg")
        for _ in range(3):
            baker.make(
                "core.VideoMetadata",
                tournament=tournament,
                team1=team1,
                team2=team2,
                miniature_image=miniature,
            )
        bare = baker.make("core.VideoMetadata", tournament=tournament)

        with django_assert_max_num_queries(8):
            response = api_client.get(
                reverse("tournament-videos", args=[tournament.pk]),
                {"no_embed": "1", "fields": "pk,team1_name,team2_name,miniature_url"},
            )

        rows = {row["pk"]: row for row in response.json()}
        assert len(rows) == 4
        assert rows[bare.pk]["team1_name"] is None
        assert rows[bare.pk]["miniature_url"] is None
        some = next(row for pk, row in rows.items() if pk != bare.pk)
        assert (some["team1_name"], some["team2_name"]) == (team1.name, team2.name)
        assert some["miniature_url"].endswith("/tmp/m.jpeg")
