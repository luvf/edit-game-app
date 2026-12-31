"""Tests for the render queue forecast: how long each unfinished job takes."""

from __future__ import annotations

import datetime as dt
import json

import pytest
from django.urls import reverse
from model_bakery import baker

from core.models.job_log import JobLog
from core.models.render_queue.base import RenderQueueItemBase
from core.utils import media_probe
from core.utils.media_probe import MediaInfo, media_info
from core.utils.render_forecast import (
    DEFAULT_SECONDS,
    DEFAULT_SPEEDS,
    SpeedModel,
    Workload,
    _candidates,
    forecast,
    worker_order,
)

JobType = RenderQueueItemBase.JobType
Status = RenderQueueItemBase.Status


def _log(job_type="GAME_ARCHIVE", preset="archive", height=1080, **kwargs):
    return JobLog(
        job_type=job_type,
        preset=preset,
        source_height=height,
        status=JobLog.Status.OK,
        **kwargs,
    )


class TestSpeedModel:
    def test_the_median_speed_of_its_kind_makes_the_time(self):
        model = SpeedModel(
            [
                _log(input_duration=1000, elapsed=1000),
                _log(input_duration=500, elapsed=1000),
                _log(input_duration=800, elapsed=1000),
            ]
        )

        estimate = model.estimate("GAME_ARCHIVE", "archive", Workload(1600, 1080))

        assert (estimate.seconds, estimate.basis, estimate.samples) == (
            2000,
            "history",
            3,
        )

    def test_a_4k_source_takes_the_speed_of_4k_sources(self):
        model = SpeedModel(
            [
                _log(height=1080, input_duration=1000, elapsed=1000),
                _log(height=2160, input_duration=500, elapsed=1000),
            ]
        )

        estimate = model.estimate("GAME_ARCHIVE", "archive", Workload(500, 2160))

        assert estimate.seconds == 1000

    def test_another_preset_falls_back_on_its_kind_of_job(self):
        model = SpeedModel([_log(preset="archive", input_duration=900, elapsed=900)])

        estimate = model.estimate("GAME_ARCHIVE", "high", Workload(600, 1080))

        assert (estimate.seconds, estimate.basis) == (600, "history")

    def test_a_cut_render_goes_through_its_own_length(self):
        model = SpeedModel(
            [
                _log(
                    "CUT_RENDER",
                    "youtube",
                    input_duration=3600,
                    output_duration=600,
                    elapsed=1200,
                )
            ]
        )

        estimate = model.estimate("CUT_RENDER", "youtube", Workload(300, 1080))

        assert estimate.seconds == 600

    def test_without_history_a_default_says_so(self):
        estimate = SpeedModel([]).estimate("GAME_PROXY", "low", Workload(300, 2160))

        assert estimate.basis == "default"
        assert estimate.seconds == pytest.approx(
            300 / DEFAULT_SPEEDS[(JobType.GAME_PROXY,)]
        )

    def test_an_ml_cut_takes_the_time_ml_cuts_took(self):
        model = SpeedModel(
            [_log("ML_CUT", "", elapsed=100), _log("ML_CUT", "", elapsed=140)]
        )

        assert model.estimate("ML_CUT", "", Workload()).seconds == 120
        assert (
            SpeedModel([]).estimate("ML_CUT", "", Workload()).seconds
            == (DEFAULT_SECONDS[JobType.ML_CUT])
        )

    def test_unknown_footage_takes_the_usual_time_of_its_kind(self):
        model = SpeedModel([_log(input_duration=100, elapsed=2000)])

        assert model.estimate("GAME_ARCHIVE", "archive", Workload()).seconds == 2000


class TestMediaInfo:
    def test_a_probe_is_kept_and_not_asked_again(self, monkeypatch, tmp_path):
        calls = []

        def _probe(path):
            calls.append(path)
            return MediaInfo(duration=60, height=1080, fps=50)

        monkeypatch.setattr(media_probe, "_probe", _probe)
        path = tmp_path / "rush.mp4"

        assert media_info([path]) == [MediaInfo(60, 1080, 50)]
        assert media_info([path]) == [MediaInfo(60, 1080, 50)]
        assert calls == [path]

    def test_an_unreadable_file_is_asked_again(self, monkeypatch, tmp_path):
        calls = []

        def _probe(path):
            calls.append(path)

        monkeypatch.setattr(media_probe, "_probe", _probe)

        assert media_info([tmp_path / "x.mp4"]) == [None]
        media_info([tmp_path / "x.mp4"])
        assert len(calls) == 2


@pytest.mark.django_db()
class TestForecast:
    def test_the_running_job_comes_first_then_by_priority_then_age(self, game):
        now = dt.datetime(2026, 11, 23, tzinfo=dt.UTC)
        old = baker.make(
            "core.RenderQueueItemArchive", game=game, status=Status.CREATED
        )
        urgent = baker.make(
            "core.RenderQueueItemArchive", game=game, status=Status.WAITING
        )
        running = baker.make(
            "core.RenderQueueItemArchive", game=game, status=Status.RUNNING
        )
        baker.make("core.RenderQueueItemArchive", game=game, status=Status.DONE)
        RenderQueueItemBase.objects.filter(pk=old.pk).update(created_at=now, priority=3)
        RenderQueueItemBase.objects.filter(pk=urgent.pk).update(
            created_at=now + dt.timedelta(hours=1), priority=1
        )

        items = list(RenderQueueItemBase.objects.all())

        assert worker_order(items) == [running.pk, urgent.pk, old.pk]

    def test_an_archive_is_estimated_from_its_rushes(self, game, monkeypatch):
        cache = {
            str(path): {"duration": 600, "height": 1080, "fps": 50}
            for path in game.rush_files()
        }
        cache_file = media_probe._cache_path()
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(cache))
        item = baker.make(
            "core.RenderQueueItemArchive", game=game, status=Status.WAITING
        )

        def _probed(path):
            raise AssertionError("probed")

        monkeypatch.setattr(media_probe, "_probe", _probed)
        # The rushes are not even on disk: known to the cache, they are not
        # looked for.
        job = forecast()["jobs"][item.pk]

        assert job["footage"] == 600 * len(game.rush_files())
        assert job["basis"] == "default"

    def test_a_cut_render_reads_the_archive_recorded_on_disk(self, game, tmp_path):
        archive = tmp_path / "archive.mp4"
        archive.write_bytes(b"x")
        video = baker.make("core.Video")
        baker.make("core.VideoFile", video=video, quality="archive", path=str(archive))
        game.archive_video = video
        game.save(update_fields=["archive_video"])
        cache_file = media_probe._cache_path()
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps({str(archive): {"duration": 900, "height": 1080, "fps": 50}})
        )
        cut = baker.make("core.Cut", game=game)
        item = baker.make("core.RenderQueueItemCut", cut=cut)

        assert _candidates(item)[0] == [archive]

    def test_the_api_gives_it(self, api_client, game):
        item = baker.make(
            "core.RenderQueueItemMlCut",
            cut=baker.make("core.Cut", game=game),
            status=Status.WAITING,
        )

        response = api_client.get(reverse("renderqueue-forecast"))

        assert response.status_code == 200
        assert response.json()["order"] == [item.pk]
        assert response.json()["jobs"][str(item.pk)]["seconds"] == 300
