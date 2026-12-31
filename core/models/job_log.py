"""A durable log of the render queue's finished jobs.

The queue rows are a to-do list: finished jobs get deleted, and a deleted
game takes its jobs with it. A `JobLog` row is written when a job ends and
keeps what it ran on, how and for how long, with no link to anything that can
disappear, so how long a kind of job takes can be measured over time.
"""

from __future__ import annotations

import json
import logging
import subprocess
from collections import Counter
from typing import TYPE_CHECKING, Any, ClassVar

from django.db import models
from django.utils.translation import gettext_lazy

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from core.models.render_queue.base import RenderQueueItemBase

logger = logging.getLogger(__name__)


class JobLog(models.Model):
    """One finished render queue job: what it ran on, with what, how long."""

    class Status(models.TextChoices):
        """How the job ended."""

        OK = "ok", gettext_lazy("ok")
        FAILED = "failed", gettext_lazy("failed")

    # The job.
    job_id = models.PositiveIntegerField(null=True, blank=True)
    job_type = models.CharField(max_length=20)
    preset = models.CharField(max_length=20, blank=True, default="")
    status = models.CharField(max_length=10, choices=Status.choices)
    error = models.TextField(blank=True, default="")
    # What it worked on, as plain values: the game or cut may be deleted.
    game_id = models.PositiveIntegerField(null=True, blank=True)
    game_name = models.CharField(max_length=255, blank=True, default="")
    tournament_name = models.CharField(max_length=255, blank=True, default="")
    cut_id = models.PositiveIntegerField(null=True, blank=True)
    cut_name = models.CharField(max_length=255, blank=True, default="")
    # The source: the tallest video stream decides, durations add up.
    source_files = models.PositiveIntegerField(null=True, blank=True)
    source_width = models.PositiveIntegerField(null=True, blank=True)
    source_height = models.PositiveIntegerField(null=True, blank=True)
    source_codec = models.CharField(max_length=20, blank=True, default="")
    source_fps = models.FloatField(null=True, blank=True)
    input_duration = models.FloatField(
        null=True, blank=True, help_text=gettext_lazy("seconds of source")
    )
    # The target, as encoded.
    target_codec = models.CharField(max_length=20, blank=True, default="")
    target_height = models.PositiveIntegerField(null=True, blank=True)
    target_fps = models.FloatField(null=True, blank=True)
    # Quality and effort, read from the command.
    encoder = models.CharField(max_length=30, blank=True, default="")
    hardware = models.CharField(max_length=10, blank=True, default="")
    hw_decode = models.BooleanField(null=True, blank=True)
    rate_mode = models.CharField(max_length=10, blank=True, default="")
    rate_value = models.CharField(max_length=20, blank=True, default="")
    effort = models.CharField(max_length=20, blank=True, default="")
    audio = models.CharField(max_length=30, blank=True, default="")
    threads = models.PositiveIntegerField(null=True, blank=True)
    #: The auto-edit run an ML cut used.
    model_run = models.CharField(max_length=100, blank=True, default="")
    # The result.
    output_duration = models.FloatField(null=True, blank=True)
    output_size = models.BigIntegerField(null=True, blank=True)
    # The time, whole then step by step.
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    elapsed = models.FloatField(
        null=True, blank=True, help_text=gettext_lazy("seconds")
    )
    prepare_seconds = models.FloatField(null=True, blank=True)
    run_seconds = models.FloatField(null=True, blank=True)
    check_seconds = models.FloatField(null=True, blank=True)
    #: Putting the result in place: resolving the destination, then copying
    #: onto it (an ffmpeg job), or attaching it to its cut (an ML cut).
    deliver_seconds = models.FloatField(null=True, blank=True)
    #: The 1-minute load average when the job started: a slow job on a busy
    #: machine is not a slow preset.
    load_at_start = models.FloatField(null=True, blank=True)
    command = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    #: The step timers a job may fill, each saved in `<step>_seconds`.
    STEPS: ClassVar[tuple[str, ...]] = ("prepare", "run", "check", "deliver")

    class Meta:
        """Model metadata."""

        db_table = "game_edit_job_log"
        ordering: ClassVar[list[str]] = ["-finished_at", "-pk"]

    def __str__(self) -> str:
        """To string representation."""
        label = self.cut_name or self.game_name or f"job {self.job_id}"
        return f"{self.job_type} {self.preset} {label} [{self.status}]"

    @property
    def speed(self) -> float | None:
        """How many seconds of footage one second of work goes through.

        A cut render encodes only part of its game, so its own length is what
        it went through; any other job goes through its whole input.
        """
        footage = (
            self.output_duration
            if self.job_type == "CUT_RENDER"
            else self.input_duration
        )
        if not footage or not self.elapsed:
            return None
        return footage / self.elapsed

    @property
    def deliver_rate(self) -> float | None:
        """Megabytes per second the output was delivered at.

        Its copy, plus resolving where it goes: a little under the copy rate.
        """
        if not self.output_size or not self.deliver_seconds:
            return None
        return self.output_size / 1e6 / self.deliver_seconds

    @classmethod
    def record(
        cls, item: RenderQueueItemBase, *, ok: bool, error: str = ""
    ) -> JobLog | None:
        """Write the log row of a job that just ended.

        Never raises: a log that cannot be written must not turn a finished
        render into a failed one.
        """
        try:
            return cls.objects.create(**cls._fields_for(item, ok=ok, error=error))
        except Exception:
            logger.exception("Could not log render queue item %s", item.pk)
            return None

    @classmethod
    def _fields_for(
        cls, item: RenderQueueItemBase, *, ok: bool, error: str
    ) -> dict[str, Any]:
        item.refresh_from_db(fields=["started_at", "finished_at"])
        fields: dict[str, Any] = {
            "job_id": item.pk,
            "job_type": item.job_type,
            "status": cls.Status.OK if ok else cls.Status.FAILED,
            "error": error,
            "started_at": item.started_at,
            "finished_at": item.finished_at,
            "load_at_start": item.load_at_start,
        }
        if item.started_at and item.finished_at:
            fields["elapsed"] = (item.finished_at - item.started_at).total_seconds()
        for step, seconds in item.step_seconds.items():
            fields[f"{step}_seconds"] = seconds

        cut = item.cut
        game = item.game
        if cut is not None:
            fields |= {"cut_id": cut.pk, "cut_name": cut.name or ""}
        if game is not None:
            fields |= {"game_id": game.pk, "game_name": game.name or ""}
            if game.tournament:
                fields["tournament_name"] = game.tournament.name

        try:
            fields |= item.log_details()
        except Exception:
            logger.exception("Could not read the details of job %s", item.pk)
        return fields


def _flag(command: Sequence[str], flag: str) -> str | None:
    """Return the value following the first `flag` of the command."""
    try:
        return command[list(command).index(flag) + 1]
    except (ValueError, IndexError):
        return None


def encoding_settings(command: Sequence[str]) -> dict[str, Any]:
    """Read the encoder, its quality and its effort from an ffmpeg command.

    The rate is the one the quality is asked with: NVENC carries a `-b:v 0`
    next to its `-cq`, which is no bitrate.
    """
    encoder = _flag(command, "-c:v") or ""
    settings: dict[str, Any] = {
        "encoder": encoder,
        "hardware": "gpu" if "nvenc" in encoder else ("cpu" if encoder else ""),
        "hw_decode": "-hwaccel" in command,
        "effort": _flag(command, "-preset") or "",
    }
    for flag, mode in (("-crf", "crf"), ("-cq", "cq"), ("-b:v", "bitrate")):
        value = _flag(command, flag)
        if value is not None:
            settings |= {"rate_mode": mode, "rate_value": value}
            break
    audio = " ".join(
        value for value in (_flag(command, "-c:a"), _flag(command, "-b:a")) if value
    )
    if audio:
        settings["audio"] = audio
    threads = _flag(command, "-threads")
    if threads and threads.isdigit():
        settings["threads"] = int(threads)
    return settings


def _fps(stream: dict[str, Any]) -> float | None:
    """Return a stream's frame rate, from `60000/1001` to 59.94."""
    for key in ("avg_frame_rate", "r_frame_rate"):
        num, _, den = str(stream.get(key) or "").partition("/")
        try:
            value = float(num) / float(den or 1)
        except (ValueError, ZeroDivisionError):
            continue
        if value > 0:
            return round(value, 3)
    return None


def _video_stream(probe: dict[str, Any]) -> dict[str, Any]:
    """Return the first video stream of an ffprobe output, or nothing."""
    return next(
        (s for s in probe.get("streams") or [] if s.get("codec_type") == "video"),
        {},
    )


def _duration(probe: dict[str, Any]) -> float | None:
    duration = (probe.get("format") or {}).get("duration")
    if duration is None:
        return None
    try:
        return float(duration)
    except (TypeError, ValueError):
        return None


def probe_media(path: Path) -> dict[str, Any] | None:
    """Return the ffprobe format and streams of a file, None when unreadable.

    A missing file is not probed: a job's source may be long gone.
    """
    if not path.exists():
        return None
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        probed: dict[str, Any] = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None
    return probed


def source_summary(paths: Sequence[Path]) -> dict[str, Any]:
    """Describe a job's sources: how many, how long, the tallest picture."""
    probes = [probe for probe in map(probe_media, paths) if probe]
    summary: dict[str, Any] = {"source_files": len(paths)}
    if not probes:
        return summary
    durations = [d for d in map(_duration, probes) if d]
    if durations:
        summary["input_duration"] = sum(durations)
    streams = [s for s in map(_video_stream, probes) if s]
    if streams:
        tallest = max(streams, key=lambda s: s.get("height") or 0)
        codecs = Counter(s.get("codec_name") or "" for s in streams)
        summary |= {
            "source_width": tallest.get("width"),
            "source_height": tallest.get("height"),
            "source_codec": codecs.most_common(1)[0][0],
            "source_fps": _fps(tallest),
        }
    return summary


def output_summary(probe: dict[str, Any] | None) -> dict[str, Any]:
    """Describe what a job produced, from the ffprobe of its output."""
    if not probe:
        return {}
    summary: dict[str, Any] = {}
    duration = _duration(probe)
    if duration:
        summary["output_duration"] = duration
    stream = _video_stream(probe)
    if stream:
        summary |= {
            "target_codec": stream.get("codec_name") or "",
            "target_height": stream.get("height"),
            "target_fps": _fps(stream),
        }
    return summary
