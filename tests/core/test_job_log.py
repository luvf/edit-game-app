"""Tests for the job log: what the worker keeps of every finished job."""

from __future__ import annotations

import pytest
from model_bakery import baker

from core.models.job_log import (
    JobLog,
    encoding_settings,
    output_summary,
    source_summary,
)
from core.models.render_queue.base import RenderQueueItemBase
from core.models.render_queue.ffmpeg import RenderQueueItemProxy
from core.utils.workers import LANES, WorkerProcess

Status = RenderQueueItemBase.Status

VALID_METADATA = {
    "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "125.0"},
    "streams": [
        {
            "codec_type": "video",
            "codec_name": "av1",
            "height": 1080,
            "width": 1920,
            "avg_frame_rate": "60000/1001",
        },
        {"codec_type": "audio", "codec_name": "aac"},
    ],
}


def process_render_queue():
    """Run the render jobs waiting, as a worker would, one after the other."""
    WorkerProcess(kinds=LANES["render"], name="test").run_pending()


class TestEncodingSettings:
    def test_a_constant_bitrate_av1_archive(self):
        command = ["ffmpeg", "-c:v", "libsvtav1", "-b:v", "8341k", "-preset", "6",
                   "-c:a", "aac", "-b:a", "192k"]  # fmt: skip

        assert encoding_settings(command) == {
            "encoder": "libsvtav1",
            "hardware": "cpu",
            "hw_decode": False,
            "effort": "6",
            "rate_mode": "bitrate",
            "rate_value": "8341k",
            "audio": "aac 192k",
        }

    def test_nvenc_asks_its_quality_with_cq_not_its_zero_bitrate(self):
        command = ["ffmpeg", "-hwaccel", "cuda", "-c:v", "hevc_nvenc", "-cq", "18",
                   "-preset", "p4", "-rc", "vbr", "-b:v", "0"]  # fmt: skip

        settings = encoding_settings(command)

        assert settings["hardware"] == "gpu"
        assert settings["hw_decode"] is True
        assert (settings["rate_mode"], settings["rate_value"]) == ("cq", "18")
        assert settings["effort"] == "p4"

    def test_x264_crf(self):
        settings = encoding_settings(
            ["-c:v", "libx264", "-preset", "slow", "-crf", "20", "-threads", "6"]
        )

        assert (settings["rate_mode"], settings["rate_value"]) == ("crf", "20")
        assert settings["threads"] == 6

    def test_no_command(self):
        assert encoding_settings([])["encoder"] == ""


class TestSummaries:
    def test_output_reads_codec_height_fps_and_length(self):
        assert output_summary(VALID_METADATA) == {
            "output_duration": 125.0,
            "target_codec": "av1",
            "target_height": 1080,
            "target_fps": 59.94,
        }

    def test_a_missing_source_is_counted_but_not_probed(self, tmp_path):
        assert source_summary([tmp_path / "gone.mp4"]) == {"source_files": 1}

    def test_sources_add_up_and_the_tallest_decides(self, monkeypatch, tmp_path):
        small, tall = tmp_path / "a.mp4", tmp_path / "b.mp4"
        probes = {
            small: {
                "format": {"duration": "60"},
                "streams": [{"codec_type": "video", "codec_name": "hevc",
                             "height": 1080, "width": 1920,
                             "avg_frame_rate": "60/1"}],
            },
            tall: {
                "format": {"duration": "30"},
                "streams": [{"codec_type": "video", "codec_name": "hevc",
                             "height": 2160, "width": 3840,
                             "avg_frame_rate": "60/1"}],
            },
        }  # fmt: skip
        monkeypatch.setattr("core.models.job_log.probe_media", probes.get)

        summary = source_summary([small, tall])

        assert summary["input_duration"] == 90
        assert (summary["source_width"], summary["source_height"]) == (3840, 2160)
        assert summary["source_codec"] == "hevc"


class TestSpeed:
    def test_a_job_goes_through_its_input(self):
        log = JobLog(job_type="GAME_ARCHIVE", input_duration=1800, elapsed=2400)

        assert log.speed == 0.75

    def test_a_cut_render_goes_through_its_own_length(self):
        log = JobLog(
            job_type="CUT_RENDER", input_duration=3600, output_duration=600, elapsed=300
        )

        assert log.speed == 2

    def test_deliver_rate_in_megabytes_per_second(self):
        log = JobLog(output_size=2_000_000_000, deliver_seconds=20)

        assert log.deliver_rate == 100


class TestWorkerLogs:
    def test_a_finished_proxy_is_logged_with_its_steps(
        self, game, monkeypatch, tmp_path
    ):
        # The fake render ends up in the working directory: keep it out of the repo.
        monkeypatch.chdir(tmp_path)

        def fake_build_command(
            self, chapter_metadata_tmp_path=None, output_file=None, overlay_dir=None
        ):
            output_file.write_bytes(b"x" * 1000)
            return ["ffmpeg", "-c:v", "libx264", "-crf", "35", "-preset", "veryfast"]

        monkeypatch.setattr(RenderQueueItemProxy, "build_command", fake_build_command)
        monkeypatch.setattr(RenderQueueItemProxy, "_run_subprocess", lambda s, c: None)
        monkeypatch.setattr(
            RenderQueueItemProxy, "_probe_file", lambda s, p: VALID_METADATA
        )
        item = baker.make("core.RenderQueueItemProxy", game=game, preset="low")

        process_render_queue()

        log = JobLog.objects.get(job_id=item.pk)
        assert log.status == JobLog.Status.OK
        assert log.job_type == "GAME_PROXY"
        assert (log.game_id, log.game_name) == (game.pk, game.name)
        assert (log.encoder, log.rate_mode, log.rate_value) == ("libx264", "crf", "35")
        assert (log.target_codec, log.output_duration) == ("av1", 125.0)
        assert log.output_size == 1000
        assert log.elapsed is not None
        assert log.load_at_start is not None
        for step in JobLog.STEPS:
            assert getattr(log, f"{step}_seconds") is not None

    def test_a_failed_job_is_logged_with_its_error(self, game, monkeypatch):
        def _fail(self):
            with self.timed("run"):
                raise RuntimeError("disk gone")

        monkeypatch.setattr(RenderQueueItemProxy, "_execute", _fail)
        item = baker.make("core.RenderQueueItemProxy", game=game)

        process_render_queue()

        log = JobLog.objects.get(job_id=item.pk)
        assert log.status == JobLog.Status.FAILED
        assert "disk gone" in log.error
        assert log.run_seconds is not None

    def test_a_log_that_cannot_be_written_does_not_fail_the_job(
        self, game, monkeypatch
    ):
        monkeypatch.setattr(RenderQueueItemProxy, "_execute", lambda self: None)

        def _broken(*args, **kwargs):
            raise RuntimeError("no log")

        monkeypatch.setattr(JobLog.objects, "create", _broken)
        item = baker.make("core.RenderQueueItemProxy", game=game)

        process_render_queue()

        item.refresh_from_db()
        assert item.status == Status.DONE

    def test_the_log_outlives_its_game(self, game, monkeypatch):
        monkeypatch.setattr(RenderQueueItemProxy, "_execute", lambda self: None)
        baker.make("core.RenderQueueItemProxy", game=game)
        process_render_queue()

        game.delete()

        assert JobLog.objects.count() == 1


class TestConcreteRowUnreadable:
    def test_the_job_fails_and_the_queue_goes_on(self, game, monkeypatch):
        def _unreadable(self):
            raise RenderQueueItemProxy.DoesNotExist("row gone")

        monkeypatch.setattr(RenderQueueItemBase, "concrete", _unreadable)
        item = baker.make("core.RenderQueueItemProxy", game=game)

        process_render_queue()

        item.refresh_from_db()
        assert item.status == Status.FAILED
        assert "row gone" in item.error
        assert JobLog.objects.get(job_id=item.pk).status == JobLog.Status.FAILED


def test_steps_are_timed_even_when_they_fail(game):
    item = baker.make("core.RenderQueueItemProxy", game=game)

    with pytest.raises(ValueError, match="x"), item.timed("deliver"):
        raise ValueError("x")

    assert item.step_seconds["deliver"] >= 0
