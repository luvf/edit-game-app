"""Tests for core.models.media (TmpImage, VideoMetadata, YTVideo).

External I/O is always mocked: `get_chapters`/`get_frame` (ffmpeg/moviepy),
`generate_miniature` (PIL composition), and `YTInteraction` (YouTube OAuth +
network) are never exercised for real here.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from model_bakery import baker
from PIL import Image

from core.models.media import (
    NoPublishableRenderError,
    TmpImage,
    VideoMetadata,
    YTVideo,
    looks_like_short,
    match_title,
)
from core.models.tournament import Team, Tournament
from core.youtube_interaction.yt_interaction import (
    YOUTUBE_TITLE_MAX,
    YtVideoMetadata,
    fit_title,
)


class TestTmpImageFromPil:
    def test_saves_image_as_jpeg(self, db):
        img = Image.new("RGB", (10, 10), color="red")
        tmp_image = TmpImage(name="test.jpeg")

        tmp_image.from_pil(img)

        assert tmp_image.image.name
        tmp_image.image.seek(0)
        assert Image.open(tmp_image.image).format == "JPEG"


class TestTmpImageDelete:
    def test_removes_the_underlying_storage_file(self, db):
        img = Image.new("RGB", (10, 10), color="blue")
        tmp_image = TmpImage(name="test2.jpeg")
        tmp_image.from_pil(img)
        tmp_image.save()

        storage = tmp_image.image.storage
        name = tmp_image.image.name
        assert storage.exists(name)

        tmp_image.delete()

        assert not storage.exists(name)


class TestDescription:
    def test_builds_description_with_chapters(self, tournament, monkeypatch):
        team1 = baker.make("core.Team", name="Alpha")
        team2 = baker.make("core.Team", name="Beta")
        tournament.tugeny_link = "http://tugeny"
        tournament.JTR = "JTR info"
        tournament.save()
        monkeypatch.setattr(
            "core.models.media.get_chapters",
            lambda video_file: [(0.0, 1.0), (65.0, 2.0)],
        )

        description = VideoMetadata.objects.description(
            tournament, "match.mp4", team1, team2
        )

        assert description.startswith("Alpha vs Beta")
        assert str(tournament.date) in description
        assert "http://tugeny" in description
        assert "JTR info" in description
        assert "00:00 Point 1" in description
        assert "01:05 Point 2" in description


class TestVideoMetadataManagerCreate:
    def test_computes_derived_fields(self, game, render_factory, monkeypatch):
        tournament = game.tournament
        team1 = baker.make("core.Team", name="Alpha")
        team2 = baker.make("core.Team", name="Beta")
        monkeypatch.setattr("core.models.media.get_chapters", lambda video_file: [])
        video, _ = render_factory(game, "youtube")

        vm = VideoMetadata.objects.create(
            name="match.mp4",
            tournament=tournament,
            video=video,
            team1=team1,
            team2=team2,
            time_code=0.5,
        )

        assert vm.video_name == fit_title(
            f"Alpha vs Beta | {tournament.name} {tournament.date.year} [Jugger]"
        )
        assert "Alpha vs Beta" in vm.description
        assert vm.publication_date.hour == 18

    @pytest.mark.parametrize("qualities", [(), ("medium", "low")])
    def test_refuses_a_render_that_cannot_be_published(
        self, game, render_factory, qualities
    ):
        video, _ = render_factory(game, *qualities)

        with pytest.raises(NoPublishableRenderError):
            VideoMetadata.objects.create(
                name="match.mp4",
                tournament=game.tournament,
                video=video,
                team1=game.team1,
                team2=game.team2,
                time_code=0.5,
            )

    def test_refuses_no_render_at_all(self, game):
        with pytest.raises(NoPublishableRenderError):
            VideoMetadata.objects.create(
                name="match.mp4",
                tournament=game.tournament,
                team1=game.team1,
                team2=game.team2,
                time_code=0.5,
            )


class TestResetTeams:
    def test_uses_identify_team(self, tournament):
        team_a = baker.make("core.Team", name="Alpha", short_name="ALP")
        team_b = baker.make("core.Team", name="Beta", short_name="BET")
        vm = VideoMetadata(name="clip_ALP_vs_BET.mp4", tournament=tournament)

        vm.reset_teams()

        assert {vm.team1, vm.team2} == {team_a, team_b}


class TestResetDescriptionAndVidName:
    def test_raise_without_tournament_or_teams(self, tournament):
        vm = VideoMetadata(name="x", tournament=None)
        with pytest.raises(ValueError, match="not set"):
            vm.reset_description()
        with pytest.raises(ValueError, match="not set"):
            vm.reset_vid_name()

    def test_reset_description_builds_from_chapters(self, tournament, monkeypatch):
        team1 = baker.make("core.Team", name="Alpha")
        team2 = baker.make("core.Team", name="Beta")
        monkeypatch.setattr("core.models.media.get_chapters", lambda video_file: [])
        vm = VideoMetadata(
            name="match.mp4", tournament=tournament, team1=team1, team2=team2
        )

        vm.reset_description()

        assert "Alpha vs Beta" in vm.description

    def test_reset_vid_name(self, tournament):
        team1 = baker.make("core.Team", name="Alpha")
        team2 = baker.make("core.Team", name="Beta")
        vm = VideoMetadata(
            name="match.mp4", tournament=tournament, team1=team1, team2=team2
        )

        vm.reset_vid_name()

        assert vm.video_name == fit_title(
            f"Alpha vs Beta | {tournament.name} {tournament.date.year} [Jugger]"
        )


class TestMakeMetadata:
    def test_raises_without_teams(self, tournament):
        vm = VideoMetadata(name="x", tournament=tournament)
        with pytest.raises(ValueError, match="Teams are not set"):
            vm.make_metadata()

    def test_builds_context(self, tournament):
        team1 = baker.make("core.Team", name="Alpha")
        team2 = baker.make("core.Team", name="Beta")
        tournament.name = "Cup"
        vm = VideoMetadata(
            name="x",
            tournament=tournament,
            team1=team1,
            team2=team2,
            description="desc text",
            publication_date=datetime(2024, 1, 2, 15, 30, tzinfo=UTC),
        )

        context = vm.make_metadata()

        assert (
            context["vid_name"]
            == f"Alpha vs Beta | {tournament.name} {tournament.date.year} [Jugger]"
        )
        assert context["description"] == "desc text"
        assert context["pub_date"] == "2024-01-02T15:30"


class TestVideoMetadataDelete:
    def test_deletes_miniature_image_storage_file(self, tournament):
        team1 = baker.make("core.Team", name="Alpha")
        team2 = baker.make("core.Team", name="Beta")
        img = Image.new("RGB", (5, 5))
        miniature = TmpImage(name="mini.jpeg")
        miniature.from_pil(img)
        miniature.save()

        vm = VideoMetadata(
            name="x",
            tournament=tournament,
            team1=team1,
            team2=team2,
            miniature_image=miniature,
        )
        vm.save()

        storage = miniature.image.storage
        file_name = miniature.image.name

        vm.delete()

        assert not storage.exists(file_name)


class TestGenerateMiniature:
    def test_raises_without_tournament(self, db):
        vm = VideoMetadata(name="match.mp4")
        with pytest.raises(ValueError, match="Tournament is not set"):
            vm.generate_miniature()

    def test_raises_without_teams(self, tournament, monkeypatch):
        monkeypatch.setattr(
            "core.models.media.get_frame", lambda path, tc: Image.new("RGB", (5, 5))
        )
        vm = VideoMetadata(name="match.mp4", tournament=tournament, time_code=0.1)

        with pytest.raises(ValueError, match="Teams are not set"):
            vm.generate_miniature()

    def test_generates_and_persists_base_and_miniature_images(
        self, tournament, monkeypatch
    ):
        team1 = baker.make("core.Team", name="Alpha")
        team2 = baker.make("core.Team", name="Beta")
        frame_img = Image.new("RGB", (20, 10), color="green")
        thumb_img = Image.new("RGB", (20, 10), color="yellow")

        monkeypatch.setattr("core.models.media.get_frame", lambda path, tc: frame_img)
        monkeypatch.setattr(
            "core.models.media.generate_miniature", lambda **kwargs: thumb_img
        )

        vm = VideoMetadata(
            name="match.mp4",
            tournament=tournament,
            team1=team1,
            team2=team2,
            time_code=0.25,
        )

        vm.generate_miniature()

        assert vm.pk is not None
        assert vm.base_image is not None
        assert vm.miniature_image is not None


class TestUpdateLinkedVideo:
    def test_links_video_by_matching_title(self, tournament):
        team1 = baker.make("core.Team")
        team2 = baker.make("core.Team")
        vm = VideoMetadata(
            name="Finale",
            tournament=tournament,
            team1=team1,
            team2=team2,
            video_name="Finale video",
        )
        vm.save()
        yt = baker.make("core.YTVideo", title="Finale", video_id="abc123")

        YTVideo.objects.update_linked_video()

        yt.refresh_from_db()
        assert yt.linked_video == vm

    def test_scopes_to_tournament_when_given(self, tournament):
        other_tournament = baker.make("core.Tournament", tournament_dir="other")
        team1 = baker.make("core.Team")
        team2 = baker.make("core.Team")
        vm_other = VideoMetadata(
            name="Finale", tournament=other_tournament, team1=team1, team2=team2
        )
        vm_other.save()
        yt = baker.make("core.YTVideo", title="Finale", video_id="xyz789")

        YTVideo.objects.update_linked_video(tournament=tournament)

        yt.refresh_from_db()
        assert yt.linked_video is None

    def test_never_unlinks_the_videos_of_another_tournament(self, tournament):
        other_tournament = baker.make("core.Tournament", tournament_dir="other")
        vm_other = VideoMetadata(name="Other", tournament=other_tournament)
        vm_other.save()
        linked = baker.make(
            "core.YTVideo", title="Unrelated", video_id="l1", linked_video=vm_other
        )

        YTVideo.objects.update_linked_video(tournament=tournament)

        linked.refresh_from_db()
        assert linked.linked_video == vm_other

    def test_links_every_video_of_a_title_the_newest_as_target(self, tournament):
        vm = VideoMetadata(name="g", video_name="MH vs LP | DM", tournament=tournament)
        vm.save()
        old = baker.make(
            "core.YTVideo",
            title="mh vs lp | dm",
            video_id="old",
            publication_date=datetime(2025, 1, 1, tzinfo=UTC),
        )
        new = baker.make(
            "core.YTVideo",
            title="MH vs LP | DM",
            video_id="new",
            publication_date=datetime(2026, 1, 1, tzinfo=UTC),
        )

        assert YTVideo.objects.update_linked_video() == 2

        old.refresh_from_db()
        new.refresh_from_db()
        assert (new.linked_video, old.linked_video) == (vm, vm)
        assert vm.target_yt_video() == new


class TestYTVideoUpdate:
    def test_updates_fields_from_dict(self, tournament):
        team1 = baker.make("core.Team")
        team2 = baker.make("core.Team")
        vm = VideoMetadata(name="x", tournament=tournament, team1=team1, team2=team2)
        vm.save()
        yt = YTVideo(video_id="v1", linked_video=vm)

        yt.update(
            {
                "title": "New title",
                "videoid": "v2",
                "description": "new desc",
                "date": datetime(2024, 1, 1, tzinfo=UTC),
                "privacystatus": "public",
            }
        )

        assert yt.title == "New title"
        assert yt.video_id == "v2"
        assert yt.linked_video.description == "new desc"
        assert yt.publication_date == datetime(2024, 1, 1, tzinfo=UTC)
        assert yt.privacy_status == "public"


class TestYoutubeUpdateMissing:
    """The videos the uploads list no longer gives are read again by id."""

    def _channel(self, monkeypatch, listed, by_id):
        asked = []

        class FakeInteraction:
            def __init__(self, **kwargs):
                _ = kwargs

            def get_all_videos(self):
                return list(listed)

            def read_videos(self, video_ids):
                asked.append(sorted(video_ids))
                return [video for video in by_id if video.video_id in video_ids]

        monkeypatch.setattr("core.models.media.YTInteraction", FakeInteraction)
        return asked

    def test_a_deleted_video_is_marked_missing(self, tournament, monkeypatch):
        baker.make(YTVideo, video_id="gone", title="G", privacy_status="public")
        asked = self._channel(monkeypatch, [], [])

        YTVideo.youtube_update(tournament)

        video = YTVideo.objects.get(video_id="gone")
        assert video.missing
        assert asked == [["gone"]]

    def test_an_unlisted_video_still_on_youtube_is_refreshed(
        self, tournament, monkeypatch
    ):
        baker.make(
            YTVideo, video_id="p", title="P", privacy_status="public", missing=True
        )
        private = YtVideoMetadata(
            "p", "P", "", datetime(2026, 1, 1, tzinfo=UTC), "private"
        )
        self._channel(monkeypatch, [], [private])

        YTVideo.youtube_update(tournament)

        video = YTVideo.objects.get(video_id="p")
        assert (video.privacy_status, video.missing) == ("private", False)

    def test_listed_videos_are_not_asked_again(self, tournament, monkeypatch):
        baker.make(YTVideo, video_id="v1", title="T", missing=True)
        listed = YtVideoMetadata(
            "v1",
            "T",
            "",
            datetime(2026, 1, 1, tzinfo=UTC),
            "public",
            duration=40,
            vertical=True,
        )
        asked = self._channel(monkeypatch, [listed], [])

        YTVideo.youtube_update(tournament)

        video = YTVideo.objects.get(video_id="v1")
        assert asked == []
        assert not video.missing
        assert (video.duration, video.vertical, video.is_short) == (40, True, True)


class TestLooksLikeShort:
    def test_vertical_and_short_is_a_short(self):
        assert looks_like_short("Clip", 170, vertical=True)

    def test_horizontal_is_not_a_short(self):
        assert not looks_like_short("Clip", 30, vertical=False)

    def test_too_long_is_not_a_short(self):
        assert not looks_like_short("Clip", 400, vertical=True)

    def test_shape_unknown_only_a_minute(self):
        assert looks_like_short("Clip", 59, None)
        assert not looks_like_short("Clip", 120, None)

    def test_tagged_title_is_a_short(self):
        assert looks_like_short("Beau point #Shorts", None, None)

    def test_unknown_is_not_a_short(self):
        assert not looks_like_short("Clip", None, None)


class TestYoutubeUpdateRefresh:
    """« Update YouTube »: what YouTube says replaces what we had."""

    def _channel(self, monkeypatch, *videos):
        class FakeInteraction:
            def __init__(self, **kwargs):
                _ = kwargs

            def read_videos(self, video_ids):
                _ = video_ids
                return []

            def get_all_videos(self):
                return list(videos)

        monkeypatch.setattr("core.models.media.YTInteraction", FakeInteraction)

    def test_a_video_gone_public_is_refreshed_with_the_same_title(
        self, tournament, monkeypatch
    ):
        baker.make(
            YTVideo,
            video_id="v1",
            title="T",
            privacy_status="private",
            scheduled=True,
        )
        published = datetime(2026, 10, 3, 16, tzinfo=UTC)
        self._channel(
            monkeypatch,
            YtVideoMetadata("v1", "T", "", published, "public"),
        )

        YTVideo.youtube_update(tournament)

        video = YTVideo.objects.get(video_id="v1")
        assert (video.privacy_status, video.scheduled) == ("public", False)

    def test_the_schedule_becomes_the_metadata_publication_date(
        self, tournament, monkeypatch
    ):
        metadata = VideoMetadata(name="g", tournament=tournament, time_code=0.5)
        metadata.save()
        baker.make(YTVideo, video_id="v1", title="T", linked_video=metadata)
        scheduled = datetime(2026, 12, 1, 18, tzinfo=UTC)
        self._channel(
            monkeypatch,
            YtVideoMetadata("v1", "T", "", scheduled, "private", scheduled=True),
        )

        YTVideo.youtube_update(tournament)

        metadata.refresh_from_db()
        assert metadata.publication_date == scheduled


class TestUploadDescription:
    def test_noop_without_linked_video(self, db):
        yt = YTVideo(video_id="v1", linked_video=None)
        yt.upload_description()  # should not raise

    def test_updates_from_yt_interaction_response(self, tournament, monkeypatch):
        team1 = baker.make("core.Team")
        team2 = baker.make("core.Team")
        vm = VideoMetadata(name="x", tournament=tournament, team1=team1, team2=team2)
        vm.save()
        yt = baker.make("core.YTVideo", video_id="v1", linked_video=vm)

        class FakeInteraction:
            def __init__(self, **kwargs):
                _ = kwargs

            def update_video(self, body):
                _ = body
                return YtVideoMetadata(
                    video_id="v1",
                    title="Updated",
                    description="d",
                    date=datetime(2024, 1, 1, tzinfo=UTC),
                    status="public",
                )

        monkeypatch.setattr("core.models.media.YTInteraction", FakeInteraction)

        yt.upload_description()

        yt.refresh_from_db()
        assert yt.title == "Updated"
        assert yt.privacy_status == "public"


class TestUploadMiniature:
    def test_noop_without_linked_video(self, db):
        yt = YTVideo(video_id="v1")
        yt.upload_miniature()  # should not raise

    def test_calls_set_miniature_with_image_path(self, tournament, monkeypatch):
        team1 = baker.make("core.Team")
        team2 = baker.make("core.Team")
        img = Image.new("RGB", (5, 5))
        miniature = TmpImage(name="mini.jpeg")
        miniature.from_pil(img)
        miniature.save()
        vm = VideoMetadata(
            name="x",
            tournament=tournament,
            team1=team1,
            team2=team2,
            miniature_image=miniature,
        )
        vm.save()
        yt = baker.make("core.YTVideo", video_id="v1", linked_video=vm)

        calls = []

        class FakeInteraction:
            def __init__(self, **kwargs):
                _ = kwargs

            def set_miniature(self, video_id, image_file):
                calls.append((video_id, image_file))

        monkeypatch.setattr("core.models.media.YTInteraction", FakeInteraction)

        yt.upload_miniature()

        assert calls == [("v1", miniature.path)]


class TestYoutubeUpdate:
    def test_creates_new_ytvideo_entries(self, tournament, monkeypatch):
        class FakeInteraction:
            def __init__(self, **kwargs):
                _ = kwargs

            def read_videos(self, video_ids):
                _ = video_ids
                return []

            def get_all_videos(self):
                return [
                    YtVideoMetadata(
                        video_id="vid1",
                        title="T1",
                        description="",
                        date=datetime(2024, 1, 1, tzinfo=UTC),
                        status="public",
                    )
                ]

        monkeypatch.setattr("core.models.media.YTInteraction", FakeInteraction)

        YTVideo.youtube_update(tournament)

        assert YTVideo.objects.filter(video_id="vid1", title="T1").exists()

    def test_sync_local_videos_links_matching_metadata(self, tournament, monkeypatch):
        team1 = baker.make("core.Team")
        team2 = baker.make("core.Team")
        vm = VideoMetadata(
            name="Match1", tournament=tournament, team1=team1, team2=team2
        )
        vm.save()

        class FakeInteraction:
            def __init__(self, **kwargs):
                _ = kwargs

            def read_videos(self, video_ids):
                _ = video_ids
                return []

            def get_all_videos(self):
                return [
                    YtVideoMetadata(
                        video_id="vid1",
                        title="Match1",
                        description="",
                        date=datetime(2024, 1, 1, tzinfo=UTC),
                        status="public",
                    )
                ]

        monkeypatch.setattr("core.models.media.YTInteraction", FakeInteraction)

        YTVideo.youtube_update(tournament, sync_local_videos=True)

        yt = YTVideo.objects.get(video_id="vid1")
        assert yt.linked_video == vm


class TestGameSource:
    @staticmethod
    def _proxy_on_disk(game, tmp_path):
        game.video_proxy = baker.make("core.Video", name="proxy")
        game.save(update_fields=["video_proxy"])
        path = tmp_path / "proxy_low.mp4"
        path.write_bytes(b"mp4")
        baker.make(
            "core.VideoFile", video=game.video_proxy, quality="low", path=str(path)
        )
        return path

    def test_create_links_the_metadata_to_the_game_and_its_render(
        self, game, tmp_path, render_factory, monkeypatch
    ):
        self._proxy_on_disk(game, tmp_path)
        video, paths = render_factory(game, "youtube")
        read = []
        monkeypatch.setattr(
            "core.models.media.get_chapters",
            lambda video_file: read.append(video_file) or [],
        )

        vm = VideoMetadata.objects.create(
            name=game.name,
            tournament=game.tournament,
            game=game,
            video=video,
            team1=game.team1,
            team2=game.team2,
            time_code=0.5,
        )

        game.refresh_from_db()
        assert game.video_metadata == vm
        assert vm.linked_game == game
        # The chapters are those of the published render, not of the proxy.
        assert read == [paths["youtube"]]

    def test_orphan_has_no_linked_game(self, tournament):
        vm = VideoMetadata(name="match.mp4", tournament=tournament)
        vm.save()

        assert vm.linked_game is None

    def test_generate_miniature_takes_its_frame_from_the_game(
        self, game, tmp_path, monkeypatch
    ):
        source = self._proxy_on_disk(game, tmp_path)
        vm = VideoMetadata(
            name=game.name,
            tournament=game.tournament,
            team1=game.team1,
            team2=game.team2,
            time_code=0.5,
        )
        vm.save()
        game.video_metadata = vm
        game.save(update_fields=["video_metadata"])
        vm.refresh_from_db()
        read = []

        def fake_frame(path, tc):
            read.append(path)
            return Image.new("RGB", (20, 10))

        monkeypatch.setattr("core.models.media.get_frame", fake_frame)
        monkeypatch.setattr(
            "core.models.media.generate_miniature",
            lambda **kwargs: Image.new("RGB", (20, 10)),
        )

        vm.generate_miniature()

        assert read == [source]
        assert vm.miniature_image is not None


class TestRenderSource:
    """A metadata with a render takes its frame from that render."""

    @pytest.fixture()
    def frames(self, monkeypatch):
        read = []

        def fake_frame(path, tc):
            read.append(("fraction", path, tc))
            return Image.new("RGB", (20, 10))

        def fake_frame_at(path, seconds):
            read.append(("seconds", path, seconds))
            return Image.new("RGB", (20, 10))

        monkeypatch.setattr("core.models.media.get_frame", fake_frame)
        monkeypatch.setattr("core.models.media.get_frame_at", fake_frame_at)
        monkeypatch.setattr(
            "core.models.media.generate_miniature",
            lambda **kwargs: Image.new("RGB", (20, 10)),
        )
        return read

    @staticmethod
    def _metadata(game, video, **fields):
        vm = VideoMetadata(
            name=game.name,
            tournament=game.tournament,
            video=video,
            team1=game.team1,
            team2=game.team2,
            **fields,
        )
        vm.save()
        return vm

    def test_reads_the_exact_second_from_the_render(self, game, render_factory, frames):
        video, paths = render_factory(game, "high", "youtube")
        vm = self._metadata(game, video, time_code=0.5, time_seconds=754.3)

        vm.generate_miniature()

        assert frames == [("seconds", paths["youtube"], 754.3)]

    def test_falls_back_on_the_fraction_until_a_second_is_chosen(
        self, game, render_factory, frames
    ):
        video, paths = render_factory(game, "high_av1")
        vm = self._metadata(game, video, time_code=0.25)

        vm.generate_miniature()

        assert frames == [("fraction", paths["high_av1"], 0.25)]

    def test_a_render_gone_from_disk_is_reported(self, game, render_factory, frames):
        video, _ = render_factory(game, "youtube", on_disk=False)
        vm = self._metadata(game, video, time_seconds=10.0)

        with pytest.raises(NoPublishableRenderError):
            vm.generate_miniature()

    def test_source_file_is_none_without_a_render(self, game):
        vm = VideoMetadata(name=game.name, tournament=game.tournament)

        assert vm.source_file() is None


class TestMatchTitle:
    @staticmethod
    def title(tournament_name, team1="Alpha", team2="Beta"):
        tournament = Tournament(name=tournament_name, date=date(2026, 4, 25))
        return match_title(Team(name=team1), Team(name=team2), tournament)

    def test_the_year_is_added(self):
        assert self.title("Rettichcup") == "Alpha vs Beta | Rettichcup 2026 [Jugger]"

    def test_a_year_in_the_name_is_not_doubled(self):
        assert self.title("WCC 2026") == "Alpha vs Beta | WCC 2026 [Jugger]"

    def test_the_ending_goes_before_the_tournament_is_cut(self):
        title = self.title("T" * 35, "A" * 25, "B" * 25)

        assert title.endswith(" 2026")
        assert len(title) <= YOUTUBE_TITLE_MAX
