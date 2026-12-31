"""Tests for core.youtube_interaction.yt_interaction.YtVideoMetadata (pure logic only).

YTInteraction itself requires real Google OAuth credentials and network access
and is out of scope for this pass.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from core.youtube_interaction.yt_interaction import (
    YtVideoMetadata,
    apply_details,
    apply_status,
    parse_duration,
    parse_youtube_date,
)


class TestToJson:
    def test_public_video_has_empty_status(self):
        meta = YtVideoMetadata(
            "id1", "title", "desc", datetime(2020, 1, 1, tzinfo=UTC), "public"
        )
        body = meta.to_json()
        assert body["id"] == "id1"
        assert body["snippet"]["title"] == "title"
        assert body["snippet"]["description"] == "desc"
        assert body["status"] == {}


class TestSetStatus:
    def test_future_private_date_schedules_publish(self):
        future = datetime.now(UTC) + timedelta(days=1)
        meta = YtVideoMetadata("id1", "t", "d", future, "private")

        assert meta._set_status() == {
            "privacyStatus": "private",
            "publishAt": future.isoformat(),
            "embeddable": True,
        }

    def test_past_private_date_returns_empty(self):
        past = datetime.now(UTC) - timedelta(days=1)
        meta = YtVideoMetadata("id1", "t", "d", past, "private")

        assert meta._set_status() == {}

    def test_future_unlisted_date_also_schedules_publish(self):
        future = datetime.now(UTC) + timedelta(days=1)
        meta = YtVideoMetadata("id1", "t", "d", future, "unlisted")

        assert meta._set_status()["privacyStatus"] == "private"

    def test_public_status_ignores_date(self):
        future = datetime.now(UTC) + timedelta(days=1)
        meta = YtVideoMetadata("id1", "t", "d", future, "public")

        assert meta._set_status() == {}


class TestFromJson:
    def test_video_kind_uses_id_and_publish_at(self):
        data = {
            "kind": "youtube#video",
            "id": "vid123",
            "snippet": {"title": "T", "description": "D"},
            "status": {
                "privacyStatus": "private",
                "publishAt": "2024-01-01T10:00:00+00:00",
            },
        }
        meta = YtVideoMetadata.from_json(data)

        assert meta.video_id == "vid123"
        assert meta.title == "T"
        assert meta.description == "D"
        assert meta.status == "private"
        assert meta.date == datetime(2024, 1, 1, 10, 0, 0, tzinfo=UTC)
        assert meta.scheduled is True

    def test_playlist_item_uses_resource_id_and_published_at(self):
        data = {
            "kind": "youtube#playlistItem",
            "snippet": {
                "title": "T2",
                "description": "D2",
                "publishedAt": "2023-05-05T08:00:00+00:00",
                "resourceId": {"videoId": "vidABC"},
            },
            "status": {"privacyStatus": "public"},
        }
        meta = YtVideoMetadata.from_json(data)

        assert meta.video_id == "vidABC"
        assert meta.status == "public"
        assert meta.date == datetime(2023, 5, 5, 8, 0, 0, tzinfo=UTC)
        assert meta.scheduled is False


class TestParseYoutubeDate:
    def test_reads_z_and_milliseconds_in_utc(self):
        assert parse_youtube_date("2026-10-03T16:00:00Z") == datetime(
            2026, 10, 3, 16, tzinfo=UTC
        )
        assert parse_youtube_date("2026-10-03T16:00:00.000Z") == datetime(
            2026, 10, 3, 16, tzinfo=UTC
        )

    def test_converts_an_offset_to_utc(self):
        assert parse_youtube_date("2026-10-03T18:00:00+02:00") == datetime(
            2026, 10, 3, 16, tzinfo=UTC
        )


class TestApplyStatus:
    def _uploaded(self):
        return YtVideoMetadata(
            video_id="v",
            title="T",
            description="",
            date=datetime(2026, 9, 28, tzinfo=UTC),
            status="private",
        )

    def test_a_scheduled_video_takes_its_publish_date(self):
        video = self._uploaded()

        apply_status(
            video,
            {"privacyStatus": "private", "publishAt": "2026-10-03T16:00:00Z"},
        )

        assert video.scheduled is True
        assert video.date == datetime(2026, 10, 3, 16, tzinfo=UTC)

    def test_a_published_video_keeps_its_upload_date(self):
        video = self._uploaded()

        apply_status(video, {"privacyStatus": "public"})

        assert (video.status, video.scheduled) == ("public", False)
        assert video.date == datetime(2026, 9, 28, tzinfo=UTC)


class TestParseDuration:
    def test_minutes_and_seconds(self):
        assert parse_duration("PT2M5S") == 125

    def test_hours(self):
        assert parse_duration("PT1H0M1S") == 3601

    def test_days(self):
        assert parse_duration("P1DT1S") == 86401

    def test_zero(self):
        assert parse_duration("P0D") == 0

    def test_unreadable(self):
        assert parse_duration("bogus") is None


class TestApplyDetails:
    def _video(self):
        return YtVideoMetadata("v", "T", "", datetime(2026, 1, 1, tzinfo=UTC), "x")

    def test_reads_status_duration_and_shape(self):
        video = self._video()
        apply_details(
            video,
            {
                "status": {"privacyStatus": "private"},
                "contentDetails": {"duration": "PT45S"},
                "player": {"embedWidth": "180", "embedHeight": "320"},
            },
        )
        assert (video.status, video.duration, video.vertical) == ("private", 45, True)

    def test_horizontal_player(self):
        video = self._video()
        apply_details(video, {"player": {"embedWidth": 320, "embedHeight": 180}})
        assert video.vertical is False

    def test_no_player_size_leaves_shape_unknown(self):
        video = self._video()
        apply_details(video, {"player": {"embedHtml": "<iframe>"}})
        assert video.vertical is None


class TestExpiredToken:
    """A token Google no longer accepts is noticed, and signed in again."""

    @staticmethod
    def interaction(tmp_path, monkeypatch):
        from core.youtube_interaction.yt_interaction import YTInteraction

        monkeypatch.setattr(YTInteraction, "_create_service", lambda self: object())
        monkeypatch.setattr(YTInteraction, "CLIENT_SECRET_FILE", "secret.json")
        return YTInteraction(token_file=tmp_path / "t.pickle", channel_id="UC")

    def test_a_refused_refresh_signs_in_again(self, tmp_path, monkeypatch):
        from google.auth.exceptions import RefreshError

        import core.youtube_interaction.yt_interaction as module

        interaction = self.interaction(tmp_path, monkeypatch)

        class Old:
            expired = True
            refresh_token = "r"

            def refresh(self, request):
                raise RefreshError("invalid_grant")

        fresh = object()

        class Flow:
            def run_local_server(self, **kwargs):
                assert kwargs["timeout_seconds"] == interaction.SIGN_IN_TIMEOUT
                return fresh

        monkeypatch.setattr(
            module.InstalledAppFlow,
            "from_client_secrets_file",
            lambda *args, **kwargs: Flow(),
        )

        assert interaction._renew(Old()) is fresh

    def test_a_good_refresh_does_not_ask_the_user(self, tmp_path, monkeypatch):
        interaction = self.interaction(tmp_path, monkeypatch)

        class Old:
            expired = True
            refresh_token = "r"

            def refresh(self, request):
                pass

        old = Old()

        assert interaction._renew(old) is old

    def test_nobody_answering_is_told(self, tmp_path, monkeypatch):
        import core.youtube_interaction.yt_interaction as module

        interaction = self.interaction(tmp_path, monkeypatch)

        class Flow:
            def run_local_server(self, **kwargs):
                raise TimeoutError("no answer")

        monkeypatch.setattr(
            module.InstalledAppFlow,
            "from_client_secrets_file",
            lambda *args, **kwargs: Flow(),
        )

        with pytest.raises(module.YouTubeSignInError):
            interaction._renew(None)

    def test_the_api_answers_409_not_500(self, api_client, db, monkeypatch):
        from core.models.media import YTChannel, YTVideo
        from core.youtube_interaction.yt_interaction import YouTubeSignInError

        def fail(*args, **kwargs):
            raise YouTubeSignInError("ended")

        monkeypatch.setattr(YTVideo, "youtube_update", fail)
        YTChannel.default()

        answer = api_client.post("/api/yt_videos/refresh/", {})

        assert answer.status_code == 409
        assert answer.json()["code"] == "youtube_sign_in"
