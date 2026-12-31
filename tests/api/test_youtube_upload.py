"""Uploading a render to YouTube: asking for it, queueing it, running it."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from django.contrib.auth.models import Group
from model_bakery import baker
from rest_framework.test import APIClient

from core.models.media import YTApiCall, YTApiKey, YTChannel, YTVideo
from core.models.render_queue.base import RenderQueueItemBase as Item
from core.models.render_queue.upload import RenderQueueItemYouTubeUpload as Upload
from core.tasks import next_render_item
from core.youtube_interaction.yt_interaction import YTInteraction, YtVideoMetadata

Status = Item.Status


@pytest.fixture()
def render(db, tmp_path):
    """A video with a YouTube render on disk, and its metadata."""
    video = baker.make("core.Video")
    path = tmp_path / "render.mp4"
    path.write_bytes(b"video")
    video_file = baker.make(
        "core.VideoFile", video=video, quality="youtube", format="mp4"
    )
    video_file.set_real_path(path)
    return baker.make(
        "core.VideoMetadata",
        name="G1",
        video=video,
        video_name="G1 vs A vs B | T [JUGGER]",
        description="desc",
    )


@pytest.fixture()
def channel(db):
    return YTChannel.objects.create(name="Club")


@pytest.fixture()
def editor(db, django_user_model, channel):
    user = django_user_model.objects.create_user("ed", password="pw")
    user.groups.add(Group.objects.get(name="editor"))
    channel.users.add(user)
    return user


@pytest.fixture()
def client(editor):
    client = APIClient()
    client.force_authenticate(editor)
    return client


class TestAsking:
    def url(self, metadata):
        return f"/api/video_metadatas/{metadata.pk}/upload-video/"

    def test_queues_a_private_upload_by_default(self, client, render, channel):
        answer = client.post(self.url(render), {"channel": channel.pk}, format="json")

        assert answer.status_code == 201
        job = Upload.objects.get()
        assert (job.privacy, job.channel, job.status) == ("private", channel, "WAITING")

    def test_unlisted_may_be_asked(self, client, render, channel):
        client.post(
            self.url(render),
            {"channel": channel.pk, "privacy": "unlisted"},
            format="json",
        )

        assert Upload.objects.get().privacy == "unlisted"

    def test_public_is_not_offered(self, client, render, channel):
        answer = client.post(
            self.url(render),
            {"channel": channel.pk, "privacy": "public"},
            format="json",
        )

        assert answer.status_code == 400
        assert answer.json()["code"] == "privacy"
        assert not Upload.objects.exists()

    def test_a_channel_not_given_is_refused(self, client, render):
        other = YTChannel.objects.create(name="Other")

        answer = client.post(self.url(render), {"channel": other.pk}, format="json")

        assert answer.status_code == 403

    def test_the_right_is_needed(self, render, channel, django_user_model):
        user = django_user_model.objects.create_user("nobody", password="pw")
        channel.users.add(user)
        client = APIClient()
        client.force_authenticate(user)

        answer = client.post(self.url(render), {"channel": channel.pk}, format="json")

        assert answer.status_code == 403

    def test_a_video_without_a_name_is_refused(self, client, render, channel):
        render.name = " "
        render.save()

        answer = client.post(self.url(render), {"channel": channel.pk}, format="json")

        assert answer.status_code == 400
        assert answer.json()["code"] == "title"

    def test_without_render_on_disk_is_told(self, client, channel):
        metadata = baker.make(
            "core.VideoMetadata", name="N", video_name="N", video=None
        )

        answer = client.post(self.url(metadata), {"channel": channel.pk}, format="json")

        assert answer.status_code == 409
        assert answer.json()["code"] == "no_render"

    def test_a_second_upload_waits_for_a_confirmation(self, client, render, channel):
        yt = YTVideo.objects.create(video_id="abc", title="t", channel=channel)
        yt.link_to(render)

        first = client.post(self.url(render), {"channel": channel.pk}, format="json")
        sure = client.post(
            self.url(render), {"channel": channel.pk, "confirm": True}, format="json"
        )

        assert first.status_code == 409
        assert first.json()["code"] == "already_uploaded"
        assert sure.status_code == 201

    def test_a_queued_upload_is_not_doubled(self, client, render, channel):
        client.post(self.url(render), {"channel": channel.pk}, format="json")

        again = client.post(
            self.url(render), {"channel": channel.pk, "confirm": True}, format="json"
        )

        assert again.status_code == 409
        assert again.json()["code"] == "already_queued"


class TestAfterTheRender:
    def cut_of(self, render):
        return baker.make("core.Cut", rendered_video=render.video)

    def test_the_upload_waits_for_the_render(
        self, client, render, channel, monkeypatch
    ):
        cut = self.cut_of(render)
        render_job = baker.make("core.RenderQueueItemCut", cut=cut, status="WAITING")
        monkeypatch.setattr(type(cut), "enqueue_cut_render", lambda *a, **k: render_job)
        monkeypatch.setattr(type(cut), "ensure_video", lambda self: None)

        answer = client.post(
            f"/api/cuts/{cut.pk}/render/",
            {
                "preset": "youtube",
                "to_queue": True,
                "upload": {"channel": channel.pk, "privacy": "private"},
            },
            format="json",
        )

        assert answer.status_code == 200
        job = Upload.objects.get()
        assert answer.json()["upload_job"] == job.pk
        assert job.waits_for_id == render_job.pk

    def test_a_high_render_may_bring_a_youtube_master_that_is_uploaded(
        self, client, render, channel, monkeypatch
    ):
        cut = self.cut_of(render)
        jobs = {
            preset: baker.make("core.RenderQueueItemCut", cut=cut, status="WAITING")
            for preset in ("high_av1", "youtube")
        }
        monkeypatch.setattr(
            type(cut), "enqueue_cut_render", lambda self, *, preset, **k: jobs[preset]
        )
        monkeypatch.setattr(type(cut), "ensure_video", lambda self: None)

        answer = client.post(
            f"/api/cuts/{cut.pk}/render/",
            {
                "preset": "high_av1",
                "to_queue": True,
                "youtube": True,
                "upload": {"channel": channel.pk},
            },
            format="json",
        )

        assert answer.status_code == 200
        assert answer.json()["pk"] == jobs["high_av1"].pk
        assert answer.json()["master_job"] == jobs["youtube"].pk
        assert Upload.objects.get().waits_for_id == jobs["youtube"].pk

    def test_a_master_without_a_channel_is_only_rendered(
        self, client, render, monkeypatch
    ):
        cut = self.cut_of(render)
        rendered: list[str] = []

        def enqueue(self, *, preset, **kwargs):
            rendered.append(preset)
            return baker.make("core.RenderQueueItemCut", cut=cut, status="WAITING")

        monkeypatch.setattr(type(cut), "enqueue_cut_render", enqueue)
        monkeypatch.setattr(type(cut), "ensure_video", lambda self: None)

        answer = client.post(
            f"/api/cuts/{cut.pk}/render/",
            {"preset": "high_av1", "to_queue": True, "youtube": True},
            format="json",
        )

        assert answer.status_code == 200
        assert rendered == ["high_av1", "youtube"]
        assert not Upload.objects.exists()

    def test_only_a_youtube_render_is_uploaded(self, client, render, channel):
        cut = self.cut_of(render)

        answer = client.post(
            f"/api/cuts/{cut.pk}/render/",
            {"preset": "medium", "upload": {"channel": channel.pk}},
            format="json",
        )

        assert answer.status_code == 400
        assert not Upload.objects.exists()

    def test_nothing_is_queued_when_the_upload_is_refused(
        self, client, render, channel, monkeypatch
    ):
        cut = self.cut_of(render)
        other = YTChannel.objects.create(name="Other")
        queued = MagicMock()
        monkeypatch.setattr(type(cut), "enqueue_cut_render", queued)
        monkeypatch.setattr(type(cut), "ensure_video", lambda self: None)

        answer = client.post(
            f"/api/cuts/{cut.pk}/render/",
            {"preset": "youtube", "upload": {"channel": other.pk}},
            format="json",
        )

        assert answer.status_code == 403
        queued.assert_not_called()


class TestBeforeTheMetadataExists:
    """The metadata is made from a render: an upload after the render makes it."""

    @pytest.fixture()
    def cut(self, db):
        tournament = baker.make("core.Tournament")
        game = baker.make(
            "core.Game",
            tournament=tournament,
            team1=baker.make("core.Team"),
            team2=baker.make("core.Team"),
            video_metadata=None,
        )
        return baker.make("core.Cut", game=game)

    def ask(self, client, cut, channel, monkeypatch):
        render_job = baker.make("core.RenderQueueItemCut", cut=cut, status="WAITING")
        monkeypatch.setattr(type(cut), "enqueue_cut_render", lambda *a, **k: render_job)
        monkeypatch.setattr(type(cut), "ensure_video", lambda self: None)
        return client.post(
            f"/api/cuts/{cut.pk}/render/",
            {"preset": "youtube", "to_queue": True, "upload": {"channel": channel.pk}},
            format="json",
        )

    def test_the_upload_is_queued_without_metadata(
        self, client, cut, channel, monkeypatch
    ):
        answer = self.ask(client, cut, channel, monkeypatch)

        assert answer.status_code == 200
        job = Upload.objects.get()
        assert (job.video_metadata, job.cut) == (None, cut)

    def test_a_game_without_teams_is_told(self, client, cut, channel, monkeypatch):
        cut.game.team1 = None
        cut.game.save()

        answer = self.ask(client, cut, channel, monkeypatch)

        assert answer.status_code == 409
        assert answer.json()["code"] == "no_teams"
        assert not Upload.objects.exists()

    def test_the_metadata_is_made_when_the_job_runs(self, cut, channel, monkeypatch):
        made = baker.make("core.VideoMetadata", name="G", video_name="G")
        calls = []

        def ensure(game):
            calls.append(game)
            return "created", made, ""

        monkeypatch.setattr("core.utils.game_metadata.ensure_game_metadata", ensure)
        job = Upload.objects.create(cut=cut, channel=channel, status="WAITING")

        assert job.concrete().ensure_metadata() == made
        job.refresh_from_db()
        assert job.video_metadata == made
        assert calls == [cut.game]

    def test_no_metadata_possible_fails_with_the_reason(
        self, cut, channel, monkeypatch
    ):
        monkeypatch.setattr(
            "core.utils.game_metadata.ensure_game_metadata",
            lambda game: ("skipped", None, "no youtube or high render"),
        )
        job = Upload.objects.create(cut=cut, channel=channel, status="WAITING")

        with pytest.raises(RuntimeError, match="no youtube or high render"):
            job.concrete().ensure_metadata()


class TestQueue:
    def make(self, render, channel, waits_for=None):
        return Upload.objects.create(
            video_metadata=render,
            channel=channel,
            waits_for=waits_for,
            status="WAITING",
        )

    def test_a_job_waits_until_its_render_is_done(self, render, channel):
        render_job = baker.make("core.RenderQueueItemCut", status="RUNNING")
        job = self.make(render, channel, waits_for=render_job)

        assert next_render_item(["UPLOAD"]) is None

        Item.objects.filter(pk=render_job.pk).update(status="DONE")

        assert next_render_item(["UPLOAD"]).pk == job.pk

    def test_a_failed_render_fails_its_upload_instead_of_leaving_it_waiting(
        self, render, channel
    ):
        from core.tasks import run_claimed_render_item

        render_job = baker.make("core.RenderQueueItemCut", status="RUNNING", worker="w")
        job = self.make(render, channel, waits_for=render_job)
        concrete = Item.objects.get(pk=render_job.pk)
        concrete.concrete = lambda: (_ for _ in ()).throw(RuntimeError("boom"))

        run_claimed_render_item(concrete)

        job.refresh_from_db()
        assert (job.status, str(render_job.pk) in job.error) == ("FAILED", True)

    def test_the_upload_lane_is_apart_from_the_renders(self):
        from core.utils.workers import parse_kinds

        assert parse_kinds("upload") == {"upload"}
        assert "upload" not in parse_kinds("render")
        assert "upload" in parse_kinds("all")

    def test_the_queue_lists_an_upload(self, client, render, channel):
        self.make(render, channel)

        assert client.get("/api/render-queue/").status_code == 200
        assert client.get("/api/render-queue/forecast/").status_code == 200


class TestRunning:
    def fake_upload(self, monkeypatch, calls):
        def upload_video(self, path, *, title, description, privacy):
            calls.append((Path(path).name, title, description, privacy))
            self.on_call("videos.insert", 1)
            from datetime import UTC, datetime

            return YtVideoMetadata(
                "NEW1", title, description, datetime(2026, 1, 1, tzinfo=UTC), privacy
            )

        monkeypatch.setattr(YTInteraction, "upload_video", upload_video)
        monkeypatch.setattr(YTInteraction, "_create_service", lambda self: object())
        monkeypatch.setattr(YTInteraction, "CLIENT_SECRET_FILE", "secret.json")
        monkeypatch.setattr(YTInteraction, "CHANNEL_ID", "UC")

    def test_uploads_links_and_counts(self, render, channel, monkeypatch):
        calls: list = []
        self.fake_upload(monkeypatch, calls)
        job = Upload.objects.create(
            video_metadata=render, channel=channel, status="WAITING"
        )

        job.concrete().run()

        # The first upload is titled by the internal name, not `video_name`.
        assert calls == [("render.mp4", render.name, "desc", "private")]
        video = YTVideo.objects.get(video_id="NEW1")
        assert video.linked_video == render
        assert video.channel == channel
        job.refresh_from_db()
        assert job.yt_video_id == video.pk
        key = YTApiKey.default()
        assert key.uploads_today() == 1
        # An upload is not a unit of the 10 000.
        assert key.used_today() == 0
        assert YTApiCall.used_today() == 0

    def test_run_again_it_does_not_upload_twice(self, render, channel, monkeypatch):
        calls: list = []
        self.fake_upload(monkeypatch, calls)
        job = Upload.objects.create(
            video_metadata=render, channel=channel, status="WAITING"
        )

        job.concrete().run()
        Upload.objects.get(pk=job.pk).run()

        assert len(calls) == 1

    def test_no_render_on_disk_fails_clearly(self, render, channel, monkeypatch):
        self.fake_upload(monkeypatch, [])
        render.video.files.all().delete()
        job = Upload.objects.create(
            video_metadata=render, channel=channel, status="WAITING"
        )

        with pytest.raises(RuntimeError, match="No YouTube or high render"):
            job.concrete().run()

    def test_a_name_removed_since_is_told_before_sending(
        self, render, channel, monkeypatch
    ):
        calls: list = []
        self.fake_upload(monkeypatch, calls)
        job = Upload.objects.create(
            video_metadata=render, channel=channel, status="WAITING"
        )
        render.name = ""
        render.save()

        with pytest.raises(RuntimeError, match="has no name"):
            job.concrete().run()

        assert calls == []

    def test_the_uploads_of_the_day_are_limited(self, render, channel, monkeypatch):
        self.fake_upload(monkeypatch, [])
        key = YTApiKey.default()
        key.daily_uploads = 1
        key.save()
        YTApiCall.objects.create(api_key=key, method="videos.insert", units=1)
        job = Upload.objects.create(
            video_metadata=render, channel=channel, status="WAITING"
        )

        with pytest.raises(RuntimeError, match="uploads of the day"):
            job.concrete().run()

    def test_a_worker_runs_it_end_to_end(self, render, channel, monkeypatch):
        from core.utils.workers import WorkerProcess, parse_kinds

        calls: list = []
        self.fake_upload(monkeypatch, calls)
        job = Upload.objects.create(
            video_metadata=render, channel=channel, status="WAITING"
        )

        WorkerProcess(kinds=parse_kinds("upload"), name="test-upload").run_pending()

        job.refresh_from_db()
        assert job.status == "DONE"
        assert len(calls) == 1

    def test_the_quota_tells_the_uploads(self, client, render, channel):
        YTApiCall.objects.create(
            api_key=YTApiKey.default(), method="videos.insert", units=1
        )

        data = client.get("/api/yt_videos/quota/").json()

        assert (data["uploads"], data["uploads_limit"]) == (1, 100)
        assert data["used"] == 0


class TestTitleLength:
    def test_a_long_title_is_cut_to_what_youtube_accepts(self):
        from core.youtube_interaction.yt_interaction import fit_title

        assert len(fit_title("x" * 150)) == 100
        # A cut never leaves a trailing space.
        assert fit_title("a" * 99 + " b") == "a" * 99

    def test_a_short_title_is_left_alone(self):
        from core.youtube_interaction.yt_interaction import fit_title

        assert fit_title("G1 vs A vs B") == "G1 vs A vs B"

    def test_the_generated_name_is_cut(self, db):
        tournament = baker.make("core.Tournament", name="T" * 60)
        team1 = baker.make("core.Team", name="A" * 40)
        team2 = baker.make("core.Team", name="B" * 40)
        metadata = baker.make(
            "core.VideoMetadata", tournament=tournament, team1=team1, team2=team2
        )

        metadata.reset_vid_name()

        assert len(metadata.video_name) == 100

    def test_the_api_refuses_a_name_longer_than_youtube_accepts(self, api_client, db):
        metadata = baker.make("core.VideoMetadata", name="N", video_name="ok")

        answer = api_client.patch(
            f"/api/video_metadatas/{metadata.pk}/",
            {"video_name": "x" * 101},
            format="json",
        )

        assert answer.status_code == 400
