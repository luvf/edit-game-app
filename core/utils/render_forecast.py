"""How long each unfinished render queue job should take.

A job that encodes footage takes a time proportional to that footage: its
speed, seconds of footage per second of work, is learned from the job log,
for its kind of job, its preset and how tall its source is (4K decodes and
scales slower than 1080p). Jobs that do not encode footage, the ML and
generated cuts, take about the time they took before.

Without history for a kind of job, a default stands in, and the estimate
says so. The front places the estimates one after the other, in the order
the worker will take the jobs, to tell when each should start and end.
"""

from __future__ import annotations

import logging
import statistics
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.models.job_log import JobLog
from core.models.render_queue.base import RenderQueueItemBase
from core.models.video import VideoFile
from core.utils.media_probe import cached_media_info, media_info
from jugger_video_manipulation.cut_json_parser import CutJsonParser
from jugger_video_manipulation.stabilise import kept_points

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from core.models.game import Game
    from core.utils.media_probe import MediaInfo

logger = logging.getLogger(__name__)

JobType = RenderQueueItemBase.JobType
Status = RenderQueueItemBase.Status

#: Jobs whose time follows their footage. A cut render goes through its own
#: length, the others through their whole input (as `JobLog.speed` counts).
FOOTAGE_JOBS = (JobType.GAME_ARCHIVE, JobType.GAME_PROXY, JobType.CUT_RENDER)

#: Speeds before any history, in seconds of footage per second of work.
#: The archive ones were measured (AV1 at 64 MB/min, 2026-11); the others
#: are guesses, replaced as soon as one such job is logged.
DEFAULT_SPEEDS: dict[tuple[str, ...], float] = {
    (JobType.GAME_ARCHIVE, "hd"): 0.74,
    (JobType.GAME_ARCHIVE, "4k"): 0.67,
    (JobType.GAME_ARCHIVE,): 0.72,
    (JobType.GAME_PROXY,): 3.0,
    (JobType.CUT_RENDER,): 0.5,
}
#: Times before any history for the jobs that do not follow their footage.
DEFAULT_SECONDS: dict[str, float] = {
    JobType.ML_CUT: 300,
    JobType.GEN_CUT: 60,
}
#: How many of the latest jobs of a kind make its speed: enough to smooth a
#: busy machine out, few enough to follow a change of preset or encoder.
SAMPLES = 30


#: The tallest picture still counted as HD.
HD_HEIGHT = 1080


def height_class(height: int | None) -> str:
    """Return `4k` above 1080 lines, `hd` otherwise."""
    return "4k" if (height or 0) > HD_HEIGHT else "hd"


@dataclass(frozen=True)
class Workload:
    """What a job has to go through: its footage, and how tall its source is."""

    footage: float | None = None
    height: int | None = None


@dataclass(frozen=True)
class Estimate:
    """How long a job should take, and on what that rests."""

    seconds: float | None
    #: `history`: learned from this many logged jobs; `default`: none logged.
    basis: str
    samples: int = 0
    footage: float | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return the estimate as the API gives it."""
        return {
            "seconds": None if self.seconds is None else round(self.seconds),
            "basis": self.basis,
            "samples": self.samples,
            "footage": None if self.footage is None else round(self.footage),
        }


class SpeedModel:
    """The speeds and times learned from the latest logged jobs of each kind."""

    def __init__(self, logs: Iterable[JobLog]) -> None:
        """Group the logged jobs, the latest first, by every key they match."""
        self.speeds: dict[tuple[str, ...], list[float]] = defaultdict(list)
        self.seconds: dict[str, list[float]] = defaultdict(list)
        for log in logs:
            if log.elapsed:
                if len(self.seconds[log.job_type]) < SAMPLES:
                    self.seconds[log.job_type].append(log.elapsed)
            speed = log.speed
            if speed is None:
                continue
            klass = height_class(log.source_height)
            for key in (
                (log.job_type, log.preset, klass),
                (log.job_type, log.preset),
                (log.job_type, klass),
                (log.job_type,),
            ):
                if len(self.speeds[key]) < SAMPLES:
                    self.speeds[key].append(speed)

    @classmethod
    def from_log(cls) -> SpeedModel:
        """Learn from the job log's successful jobs, the latest first."""
        return cls(
            JobLog.objects.filter(status=JobLog.Status.OK)
            .order_by("-finished_at", "-pk")
            .only(
                "job_type",
                "preset",
                "source_height",
                "input_duration",
                "output_duration",
                "elapsed",
            )
        )

    def estimate(self, job_type: str, preset: str, workload: Workload) -> Estimate:
        """Estimate a job from its footage, or from the time its kind takes."""
        if job_type in FOOTAGE_JOBS and workload.footage:
            klass = height_class(workload.height)
            keys = [
                (job_type, preset, klass),
                (job_type, preset),
                (job_type, klass),
                (job_type,),
            ]
            for key in keys:
                speeds = self.speeds.get(key)
                if speeds:
                    return Estimate(
                        workload.footage / statistics.median(speeds),
                        "history",
                        len(speeds),
                        workload.footage,
                    )
            for key in keys:
                if key in DEFAULT_SPEEDS:
                    return Estimate(
                        workload.footage / DEFAULT_SPEEDS[key],
                        "default",
                        footage=workload.footage,
                    )
        times = self.seconds.get(job_type)
        if times:
            return Estimate(statistics.median(times), "history", len(times))
        return Estimate(DEFAULT_SECONDS.get(job_type), "default")


def _recorded_archive(game: Game) -> list[Path]:
    """Return the game's archive file when it is recorded on disk."""
    if game.archive_video_id is None:
        return []
    path = (
        VideoFile.objects.filter(
            video_id=game.archive_video_id,
            quality=VideoFile.Quality.ARCHIVE,
            on_disk=True,
        )
        .values_list("path", flat=True)
        .first()
    )
    return [Path(path)] if path else []


def _candidates(item: RenderQueueItemBase) -> list[list[Path]]:
    """Return what a job may read, in the order it prefers.

    As the jobs choose (`Game.get_source_files`), but from what is recorded:
    an archive reads the rushes; a proxy the rushes, else the archive; a cut
    render the archive, else the rushes.
    """
    game = item.game
    if game is None:
        return []
    rushes = game.rush_files()
    if item.job_type == JobType.GAME_ARCHIVE:
        return [rushes]
    archive = _recorded_archive(game)
    if item.job_type == JobType.GAME_PROXY:
        return [rushes, archive]
    return [archive, rushes]


def _sources(item: RenderQueueItemBase) -> tuple[list[Path], list[MediaInfo]]:
    """Return what the job reads, and what is known of it, sparing the disk.

    The first choice whose files are all known to the probe cache wins:
    forecasting the queue then reads nothing off the NAS. Failing that, the
    job's first choice is probed, which only new footage needs.
    """
    candidates = [paths for paths in _candidates(item) if paths]
    for paths in candidates:
        infos = cached_media_info(paths)
        if all(infos):
            return paths, [info for info in infos if info is not None]
    if not candidates:
        return [], []
    return candidates[0], [
        info for info in media_info(candidates[0]) if info is not None
    ]


def _footage(
    item: RenderQueueItemBase, paths: list[Path], sources: list[MediaInfo]
) -> float:
    """Return the seconds a proxy or archive job encodes.

    A game that is part of its rushes is only encoded over its part.
    """
    durations = [source.duration for source in sources]
    game = item.game
    if (
        game is not None
        and len(sources) == len(paths)
        and not game.trim_for(paths).is_whole
    ):
        return game.segment_duration(durations)
    return sum(durations)


def workload(item: RenderQueueItemBase) -> Workload:
    """Return the footage a job goes through, None when it cannot be told.

    Never raises: a job whose sources are gone still gets the time its kind
    usually takes.
    """
    if item.job_type not in FOOTAGE_JOBS:
        return Workload()
    try:
        paths, sources = _sources(item)
        if not sources:
            return Workload()
        height = max((s.height or 0 for s in sources), default=0) or None
        if item.job_type != JobType.CUT_RENDER:
            return Workload(_footage(item, paths, sources), height)
        if item.cut is None:
            return Workload()
        points, _, _ = CutJsonParser(item.cut.json_file.path).parse_all()
        frames = sum(int(p["out"]) - int(p["in"]) for p in kept_points(points))
        fps = sources[0].fps
        return Workload(frames / fps if fps else None, height)
    except Exception:
        logger.exception("Could not tell the footage of job %s", item.pk)
        return Workload()


def worker_order(items: Sequence[RenderQueueItemBase]) -> list[int]:
    """Return the unfinished jobs' ids in the order the worker runs them.

    The running job first, then the jobs it will claim: by priority, then
    oldest first, as `core.tasks` claims them.
    """
    running = [i for i in items if i.status == Status.RUNNING]
    pending = sorted(
        (i for i in items if i.status in (Status.CREATED, Status.WAITING)),
        key=lambda i: (i.priority, i.created_at, i.pk),
    )
    return [i.pk for i in running + pending]


def forecast() -> dict[str, Any]:
    """Estimate every unfinished job, in the order the worker will run them."""
    items = list(
        RenderQueueItemBase.objects.filter(
            status__in=(Status.RUNNING, Status.CREATED, Status.WAITING)
        )
    )
    model = SpeedModel.from_log()
    jobs: dict[int, dict[str, Any]] = {}
    for item in items:
        try:
            concrete = item.concrete()
        except Exception:
            concrete = item
        preset = getattr(concrete, "preset", "") or ""
        jobs[item.pk] = model.estimate(
            item.job_type, preset, workload(concrete)
        ).as_dict()
    return {"order": worker_order(items), "jobs": jobs}
