"""Tests for core.models.tournament (Tournament media paths, Team.identify_team)."""

from __future__ import annotations

from pathlib import Path

from model_bakery import baker

from core.models.tournament import Team
from core.models.video import VideoFile


class TestMediaPath:
    def test_media_path_joins_storage_and_tournament_dir(self, tournament, settings):
        assert (
            tournament.media_path
            == Path(settings.TOURNAMENTS_BASE_DIR) / tournament.tournament_dir
        )


class TestTournamentMediaUrl:
    def test_url_is_the_media_url_and_the_tournament_dir(self, tournament, settings):
        settings.TOURNAMENTS_MEDIA_URL = "http://nas:8001/tournois"

        assert (
            tournament.tournament_media_url
            == f"http://nas:8001/tournois/{tournament.tournament_dir}"
        )

    def test_a_trailing_slash_in_the_folder_name_is_not_doubled(
        self, tournament, settings
    ):
        settings.TOURNAMENTS_MEDIA_URL = "http://nas:8001/tournois"
        tournament.tournament_dir = "2026_07_11_munich/"

        assert tournament.tournament_media_url == (
            "http://nas:8001/tournois/2026_07_11_munich"
        )


class TestIdentifyTeam:
    def test_no_teams_in_db_returns_none_pair(self, db):
        assert Team.identify_team("whatever.mp4") == (None, None)

    def test_two_matches_ordered_by_short_name_length(self, db):
        short = baker.make("core.Team", name="Juggernauts", short_name="JUG")
        long_ = baker.make("core.Team", name="Bears", short_name="BEAR")

        result = Team.identify_team("match_JUG_vs_BEAR.mp4")

        assert result == (long_, short)

    def test_single_match_falls_back_to_first_team(self, db):
        team_a = baker.make("core.Team", name="Alpha", short_name="ALP")
        team_b = baker.make("core.Team", name="Zulu", short_name="ZUL")

        result = Team.identify_team("clip_ZUL_only.mp4")

        assert result == (team_b, team_a)


class TestGetRenderedPath:
    def test_default_subdir(self, tournament):
        assert tournament.get_rendered_path() == tournament.media_path / "rendered"

    def test_custom_subdir(self, tournament):
        assert tournament.get_rendered_path(Path("custom")) == (
            tournament.media_path / "custom"
        )


class TestMoveRepointsVideoFiles:
    """A move of the tournament directory re-points its video files."""

    def _stale_proxy(self, game, tmp_path):
        video = baker.make("core.Video", name="proxy")
        game.video_proxy = video
        game.save(update_fields=["video_proxy"])
        return baker.make(
            "core.VideoFile",
            video=video,
            quality=VideoFile.Quality.LOW,
            format=VideoFile.Format.MP4,
            path=str(tmp_path / "old_drive" / "proxy_low.mp4"),
        )

    def _copy_to_new_dir(self, video_file, new_dir):
        tournament = video_file.video.game.tournament
        tournament.tournament_dir = new_dir
        expected = video_file.expected_path()
        expected.parent.mkdir(parents=True, exist_ok=True)
        expected.write_bytes(b"mp4")
        tournament.refresh_from_db()
        return expected

    def test_changing_the_directory_from_the_form(self, game, tmp_path, monkeypatch):
        monkeypatch.setattr(VideoFile, "probe_fps", staticmethod(lambda path: 25.0))
        video_file = self._stale_proxy(game, tmp_path)
        expected = self._copy_to_new_dir(video_file, "new-dir")
        tournament = game.tournament

        tournament.tournament_dir = "new-dir"
        tournament.save()

        video_file.refresh_from_db()
        assert video_file.path == str(expected)
        assert tournament.video_files_check[VideoFile.FileCheck.PATH_FIXED] == 1

    def test_a_save_that_does_not_move_checks_nothing(self, tournament, monkeypatch):
        calls = []
        monkeypatch.setattr(
            type(tournament), "refresh_video_files", lambda self: calls.append(1)
        )

        tournament.name = "renamed"
        tournament.save()

        assert calls == []


class TestGenerateGames:
    def test_creates_games_grouped_by_video_id_sorted_by_segment(self, tournament):
        rushs_dir = tournament.media_path / "rushs"
        rushs_dir.mkdir(parents=True, exist_ok=True)
        (rushs_dir / "GH020575.MP4").touch()
        (rushs_dir / "GH010575.MP4").touch()
        (rushs_dir / "GX010576.MP4").touch()
        (rushs_dir / "not_matching.MP4").touch()
        (rushs_dir / "GH010575.txt").touch()

        games = tournament.generate_games()

        assert len(games) == 2
        game_575 = next(g for g in games if g.name == "575")
        assert game_575.files == ["GH010575.MP4", "GH020575.MP4"]
        game_576 = next(g for g in games if g.name == "576")
        assert game_576.files == ["GX010576.MP4"]

    def test_does_not_recreate_existing_games(self, tournament):
        rushs_dir = tournament.media_path / "rushs"
        rushs_dir.mkdir(parents=True, exist_ok=True)
        (rushs_dir / "GH010575.MP4").touch()

        first_batch = tournament.generate_games()
        assert len(first_batch) == 1

        second_batch = tournament.generate_games()

        assert second_batch == []
