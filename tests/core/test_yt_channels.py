"""YouTube channels, the target video of a metadata, and the quota log."""

from __future__ import annotations

from datetime import UTC, datetime

from model_bakery import baker

from core.models.media import (
    DEFAULT_CHANNEL_NAME,
    VideoMetadata,
    YTApiCall,
    YTApiKey,
    YTChannel,
    YTVideo,
)
from core.youtube_interaction.yt_interaction import YTInteraction, YtVideoMetadata


def _metadata(tournament, name="g"):
    metadata = VideoMetadata(name=name, tournament=tournament, time_code=0.5)
    metadata.save()
    return metadata


def _video(video_id, *, when, **fields):
    return baker.make(
        YTVideo,
        video_id=video_id,
        publication_date=datetime(*when, tzinfo=UTC),
        **fields,
    )


class TestDefaultChannel:
    def test_a_new_video_goes_to_the_default_channel(self, db):
        video = baker.make(YTVideo, video_id="v")

        assert video.channel == YTChannel.default()
        assert video.channel.name == DEFAULT_CHANNEL_NAME


class TestTarget:
    def test_the_most_recent_linked_video_without_a_choice(self, tournament):
        metadata = _metadata(tournament)
        _video("old", when=(2025, 1, 1), linked_video=metadata)
        new = _video("new", when=(2026, 1, 1), linked_video=metadata)

        assert metadata.target_yt_video() == new

    def test_the_chosen_video_while_it_is_linked(self, tournament):
        metadata = _metadata(tournament)
        old = _video("old", when=(2025, 1, 1), linked_video=metadata)
        _video("new", when=(2026, 1, 1), linked_video=metadata)
        metadata.yt_target = old
        metadata.save()

        assert metadata.target_yt_video() == old

        old.link_to(None)
        metadata.refresh_from_db()
        assert metadata.target_yt_video().video_id == "new"

    def test_only_the_target_schedule_becomes_the_date(self, tournament):
        metadata = _metadata(tournament)
        metadata.publication_date = datetime(2026, 1, 1, tzinfo=UTC)
        metadata.save()
        _video("target", when=(2026, 12, 1), linked_video=metadata)
        other = _video("other", when=(2026, 6, 1), scheduled=True)

        other.link_to(metadata)

        metadata.refresh_from_db()
        assert metadata.publication_date == datetime(2026, 1, 1, tzinfo=UTC)


class TestRefreshPerChannel:
    def test_each_channel_reads_its_videos_with_its_token(
        self, db, monkeypatch, tmp_path
    ):
        other = YTChannel.objects.create(
            name="Other", token_file=str(tmp_path / "other.pickle")
        )
        tokens = []

        class FakeInteraction:
            def __init__(
                self,
                *,
                token_file=None,
                channel_id=None,
                client_secret_file=None,
                on_call=None,
            ):
                _ = channel_id, client_secret_file, on_call
                self.token_file = token_file
                tokens.append(token_file)

            def read_videos(self, video_ids):
                _ = video_ids
                return []

            def get_all_videos(self):
                video_id = "o1" if self.token_file else "j1"
                return [
                    YtVideoMetadata(
                        video_id, "T", "", datetime(2026, 1, 1, tzinfo=UTC), "public"
                    )
                ]

        monkeypatch.setattr("core.models.media.YTInteraction", FakeInteraction)

        YTVideo.youtube_update()

        assert YTVideo.objects.get(video_id="o1").channel == other
        assert YTVideo.objects.get(video_id="j1").channel == YTChannel.default()
        assert sorted(map(str, tokens)) == sorted(["None", str(other.token_file)])


class TestQuota:
    def test_every_call_is_logged_with_its_cost(self, db, monkeypatch):
        channel = YTChannel.default()
        monkeypatch.setattr(
            YTInteraction, "_create_service", lambda self: object(), raising=True
        )
        monkeypatch.setattr(YTInteraction, "CLIENT_SECRET_FILE", "secret.json")
        # Not the CHANNEL_ID of the machine's environment.
        monkeypatch.setattr(YTInteraction, "CHANNEL_ID", "UC")
        interaction = channel.interaction()
        interaction.channel_id = "UC"

        class Request:
            def execute(self):
                return {}

        interaction._execute(Request(), "videos.update")
        interaction._execute(Request(), "videos.list")

        assert YTApiCall.used_today() == 51
        assert set(YTApiCall.objects.values_list("channel", flat=True)) == {channel.pk}

    def test_the_day_starts_at_midnight_pacific(self, db):
        # 08:30 in Paris on 16/11 is still 15/11 in California.
        now = datetime(2026, 11, 16, 7, 30, tzinfo=UTC)
        start = YTApiCall.quota_day_start(now)
        assert start.astimezone(UTC) == datetime(2026, 11, 15, 8, 0, tzinfo=UTC)

    def test_a_refresh_costs_two_pages_per_fifty_videos(self, db):
        channel = YTChannel.default()
        for index in range(51):
            baker.make(YTVideo, video_id=f"v{index}", channel=channel)

        assert channel.refresh_estimate() == 1 + 2 * 2


class TestApiKeys:
    def test_a_channel_without_key_spends_on_the_default_key(self, db, monkeypatch):
        channel = YTChannel.default()
        monkeypatch.setattr(
            YTInteraction, "_create_service", lambda self: object(), raising=True
        )
        monkeypatch.setattr(YTInteraction, "CLIENT_SECRET_FILE", "secret.json")
        # Not the CHANNEL_ID of the machine's environment.
        monkeypatch.setattr(YTInteraction, "CHANNEL_ID", "UC")
        interaction = channel.interaction()
        interaction.channel_id = "UC"

        class Request:
            def execute(self):
                return {}

        interaction._execute(Request(), "videos.update")

        key = YTApiKey.default()
        assert YTApiCall.objects.get().api_key == key
        assert key.used_today() == 50

    def test_the_quota_is_counted_per_key(self, db):
        default = YTApiKey.default()
        client = YTApiKey.objects.create(name="client", daily_quota=500)
        YTApiCall.objects.create(api_key=client, method="videos.update", units=50)
        YTApiCall.objects.create(api_key=None, method="videos.list", units=1)

        assert client.used_today() == 50
        # The calls logged before there were keys belong to the default one.
        assert default.used_today() == 1
        assert YTApiCall.used_today() == 51

    def test_the_key_of_a_channel_gives_its_client_file(self, db, monkeypatch):
        key = YTApiKey.objects.create(name="client", client_secret_file="mine.json")
        channel = YTChannel.objects.create(name="Club", api_key=key)
        seen = {}

        class Fake:
            def __init__(self, **kwargs):
                seen.update(kwargs)

        monkeypatch.setattr("core.models.media.YTInteraction", Fake)
        channel.interaction()

        assert str(seen["client_secret_file"]) == "mine.json"


class TestUsableChannels:
    def test_a_user_acts_on_the_channels_they_are_given(self, db, django_user_model):
        user = django_user_model.objects.create_user("ed", password="pw")
        mine = YTChannel.objects.create(name="Mine")
        YTChannel.objects.create(name="Not mine")
        mine.users.add(user)

        assert list(YTChannel.objects.usable_by(user)) == [mine]

    def test_a_superuser_acts_on_every_channel(self, db, django_user_model):
        boss = django_user_model.objects.create_superuser("boss", password="pw")
        YTChannel.objects.create(name="A")
        YTChannel.objects.create(name="B")

        assert (
            YTChannel.objects.usable_by(boss).count() == YTChannel.objects.count() >= 2
        )
