"""The worker: takes the queued jobs of its kinds and runs them, a few at once.

    manage.py worker --kinds gpu --slots 1       # ML cuts and the analysis
    manage.py worker --kinds encode --slots 2    # renders, proxies, archives
    manage.py worker --kinds upload              # the uploads to YouTube

A worker is started with the kinds of jobs it takes (`KINDS`, or a lane of
`LANES` standing for several) and how many it runs at once (its slots). Any
number of workers may run, on one machine or several, as long as they share
the database and the storage: a job is claimed by one conditional update, so
two workers never take the same one.

The `gpu` lane holds what computes on the graphics card: the ML cuts and the
analysis of the cards (previews first, someone waits on them on the page).
The `encode` lane holds what goes through ffmpeg: one never waits for the
other, an archive of an hour and a half no longer holds an ML cut back.

While it lives, a worker touches its row in `Worker`; a job whose worker fell
silent is queued again by the others, its process stopped when it is on the
same machine. A job asked to start over (`RenderQueueItemBase.reset`) is
stopped by the worker running it, wherever that is. On SIGTERM the worker
puts its jobs back in the queue and stops: a container stops cleanly.
"""

from __future__ import annotations

import contextlib
import fcntl
import logging
import os
import signal
import socket
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO

from django.conf import settings
from django.db import close_old_connections, connection
from django.utils import timezone

from core.models.render_queue.base import RenderQueueItemBase
from core.models.worker import HEARTBEAT_EVERY, STALE_AFTER, Worker
from core.tasks import (
    claim_render_item,
    is_job_process,
    next_render_item,
    run_claimed_render_item,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

logger = logging.getLogger(__name__)

JobType = RenderQueueItemBase.JobType
Status = RenderQueueItemBase.Status

#: The analysis of the cards: the previews the browsers send, and the takes.
ANALYSIS = "analysis"
#: A render queue job type, by its kind's name.
RENDER_KINDS: dict[str, str] = {job_type.lower(): job_type for job_type in JobType}
#: Every kind of job a worker can take.
KINDS = frozenset([*RENDER_KINDS, ANALYSIS])
#: Names standing for several kinds.
LANES: dict[str, frozenset[str]] = {
    "all": KINDS,
    "gpu": frozenset(["ml_cut", ANALYSIS]),
    "encode": frozenset(["cut_render", "game_proxy", "game_archive", "gen_cut"]),
    # What goes to YouTube: it only waits on the network, so it never holds up
    # a render.
    "upload": frozenset(["upload"]),
    # The render queue as one worker ran it before the lanes, but the uploads.
    "render": frozenset(kind for kind in RENDER_KINDS if kind != "upload"),
}
#: The analysis ranks as a job of this priority among the render queue's: as
#: an ML cut, ahead of the renders and the archives.
ANALYSIS_PRIORITY = 2

#: A worker silent for this long is forgotten: its row goes.
FORGET_AFTER = timedelta(days=1)
#: Seconds between two looks for work.
POLL_SECONDS = 1.0
#: Seconds between two looks for the jobs of the workers gone.
RECOVER_EVERY = 30.0
#: Seconds between two runs of the analysis' upkeep.
UPKEEP_EVERY = 3.0
#: Seconds between two looks at the code, when the worker follows it.
CODE_CHECK_EVERY = 5.0
#: The code a job runs: a change of it starts a following worker over.
CODE_DIRS = ("core", "api", "game_autoedit", "jugger_video_manipulation", "edit_game")


class WorkerError(ValueError):
    """A worker asked for what cannot be."""


def parse_kinds(text: str | Iterable[str]) -> frozenset[str]:
    """Return the kinds named, lanes standing for theirs.

    Raises:
        WorkerError: a name is neither a kind nor a lane.
    """
    names = text.split(",") if isinstance(text, str) else list(text)
    kinds: set[str] = set()
    for raw in names:
        name = raw.strip().lower()
        if not name:
            continue
        if name in LANES:
            kinds |= LANES[name]
        elif name in KINDS:
            kinds.add(name)
        else:
            known = ", ".join(sorted([*LANES, *KINDS]))
            raise WorkerError(f"Unknown kind of job: {name!r} (known: {known})")
    if not kinds:
        raise WorkerError("A worker needs at least one kind of job.")
    return frozenset(kinds)


def default_name(kinds: Iterable[str]) -> str:
    """Return a name telling the machine and the kinds, as short as can be."""
    kinds = frozenset(kinds)
    label = next(
        (lane for lane, theirs in LANES.items() if theirs == kinds),
        "+".join(sorted(kinds)),
    )
    return f"{socket.gethostname()}:{label}"[:100]


def take_lock(name: str) -> TextIO | None:
    """Return the lock of the worker `name` on this machine, or None when held.

    Two processes of one name on a machine would take each other's jobs for
    orphans.
    """
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in name)
    path = Path(tempfile.gettempdir()) / f"edit-game-worker-{safe}.lock"
    lock = path.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    return lock


def code_stamp(base: Path | None = None) -> float:
    """Return the time the jobs' code last changed."""
    root = Path(base or settings.BASE_DIR)
    stamp = 0.0
    for folder in CODE_DIRS:
        for path in (root / folder).rglob("*.py"):
            try:
                stamp = max(stamp, path.stat().st_mtime)
            except OSError:
                continue
    return stamp


def recover_orphans(*, alive: set[str], host: str) -> list[int]:
    """Put back in the queue the jobs of the workers not in `alive`.

    Their processes are stopped when they run on `host`, this machine, and
    are still a job's: elsewhere a pid means nothing. Returns the render jobs
    queued again; the analysis' passes and previews go back as well.
    """
    from core.utils import analysis_lane, split_preview

    hosts = dict(Worker.objects.values_list("name", "host"))
    recovered = []
    running = RenderQueueItemBase.objects.filter(status=Status.RUNNING).exclude(
        worker__in=alive
    )
    for item in running:
        kill = bool(item.pid) and hosts.get(item.worker) == host
        pid = item.pid
        logger.warning(
            "Job %s was left running by worker %r: queued again",
            item.pk,
            item.worker,
        )
        item.requeue(kill=False)
        if kill and pid and is_job_process(pid):
            RenderQueueItemBase.terminate_pid(pid)
        recovered.append(item.pk)
    gone = _running_workers() - alive
    if gone:
        analysis_lane.reset_interrupted(sorted(gone))
        split_preview.reset_interrupted(sorted(gone))
    # Rows of workers long gone: their jobs are back in the queue by now.
    Worker.objects.filter(seen_at__lt=timezone.now() - FORGET_AFTER).delete()
    return recovered


def _running_workers() -> set[str]:
    """Return the names of the workers some analysis is marked run by."""
    from core.models.card import SplitPreview, TakeAnalysis

    names = set(
        TakeAnalysis.objects.filter(status=TakeAnalysis.Status.RUNNING).values_list(
            "worker", flat=True
        )
    )
    names |= set(
        SplitPreview.objects.filter(status=SplitPreview.Status.RUNNING).values_list(
            "worker", flat=True
        )
    )
    return names


@dataclass
class WorkerProcess:
    """One worker: its kinds, its slots, the jobs it runs now."""

    kinds: frozenset[str]
    slots: int = 1
    name: str = ""
    #: Start over on the new code once idle, when the code changes (the
    #: development server's workers; an image's code never changes).
    follow_code: bool = False
    host: str = field(default_factory=socket.gethostname)
    _threads: list[threading.Thread] = field(default_factory=list)
    _stopping: threading.Event = field(default_factory=threading.Event)
    _lane: Any = None
    _killed: set[int] = field(default_factory=set)
    _last: dict[str, float] = field(default_factory=dict)
    _stamp: float = 0.0
    _draining: bool = False

    def __post_init__(self) -> None:
        """Check the slots and name the worker."""
        if self.slots < 1:
            raise WorkerError("A worker needs at least one slot.")
        self.name = self.name or default_name(self.kinds)

    @property
    def job_types(self) -> list[str]:
        """Return the render queue job types this worker takes."""
        return [
            RENDER_KINDS[kind] for kind in sorted(self.kinds) if kind in RENDER_KINDS
        ]

    @property
    def analyses(self) -> bool:
        """Tell whether this worker takes the analysis of the cards."""
        return ANALYSIS in self.kinds

    # -- its row ------------------------------------------------------------

    def register(self) -> None:
        """Write this worker in the table, and take back its own leftovers.

        Jobs still marked as this worker's were left by its previous run.
        """
        Worker.objects.update_or_create(
            name=self.name,
            defaults={
                "host": self.host,
                "pid": os.getpid(),
                "kinds": sorted(self.kinds),
                "slots": self.slots,
                "started_at": timezone.now(),
                "seen_at": timezone.now(),
            },
        )
        recover_orphans(alive=Worker.alive_names() - {self.name}, host=self.host)

    def beat(self) -> None:
        """Tell the others this worker lives."""
        updated = Worker.objects.filter(name=self.name).update(seen_at=timezone.now())
        if not updated:
            # Its row was deleted (by hand, or taken for stale): write it again.
            Worker.objects.create(
                name=self.name,
                host=self.host,
                pid=os.getpid(),
                kinds=sorted(self.kinds),
                slots=self.slots,
            )

    def unregister(self) -> None:
        """Put this worker's jobs back in the queue and remove its row."""
        from core.utils import analysis_lane, split_preview

        for item in RenderQueueItemBase.objects.filter(
            status=Status.RUNNING, worker=self.name
        ):
            pid = item.pid
            item.requeue(kill=False)
            if pid and is_job_process(pid):
                RenderQueueItemBase.terminate_pid(pid)
        analysis_lane.reset_interrupted([self.name])
        split_preview.reset_interrupted([self.name])
        Worker.objects.filter(name=self.name).delete()

    # -- the jobs -----------------------------------------------------------

    def stop_cancelled(self) -> None:
        """Stop the processes of this worker's jobs asked to start over."""
        for pid in RenderQueueItemBase.objects.filter(
            status=Status.RUNNING, worker=self.name, cancel_requested=True
        ).values_list("pid", flat=True):
            if pid and pid not in self._killed and is_job_process(pid):
                self._killed.add(pid)
                RenderQueueItemBase.terminate_pid(pid)

    def lane(self) -> Any:
        """Return the analysis lane, its models kept loaded between passes."""
        if self._lane is None:
            from core.utils.analysis_lane import Lane

            self._lane = Lane()
        return self._lane

    def next_task(self) -> Callable[[], None] | None:
        """Claim the next job this worker takes, and return how to run it.

        The previews come first: someone waits on them. Then the render
        queue's jobs and the takes' analyses, by priority (the analysis as
        `ANALYSIS_PRIORITY`), then by age.
        """
        from core.utils import analysis_lane, split_preview

        if self.analyses:
            preview = split_preview.claim(self.name)
            if preview is not None:
                return lambda: self.lane().run_preview(preview)
        job = next_render_item(self.job_types) if self.job_types else None
        analysis = analysis_lane.next_waiting() if self.analyses else None
        if analysis is not None and (
            job is None
            or (ANALYSIS_PRIORITY, analysis.created_at) < (job.priority, job.created_at)
        ):
            claimed_analysis = analysis_lane.claim(self.name)
            if claimed_analysis is not None:
                return lambda: self.lane().run(claimed_analysis)
            return None
        if job is None:
            return None
        item = claim_render_item(self.job_types, self.name)
        if item is None:
            return None
        return lambda: run_claimed_render_item(item)

    def upkeep(self) -> None:
        """Queue what the cards' arrivals made ready; drop the old previews.

        Done by one worker of the analysis only, the first by name among the
        living: two would queue the same renders twice.
        """
        from core.utils import split_preview
        from core.utils.analysis_lane import enqueue_ready_takes
        from core.utils.card_games import queue_waiting_renders

        since = timezone.now() - STALE_AFTER
        living = Worker.objects.filter(seen_at__gte=since).values_list("name", "kinds")
        leader = min(
            (name for name, kinds in living if ANALYSIS in kinds), default=self.name
        )
        if leader != self.name:
            return
        split_preview.drop_old()
        queue_waiting_renders()
        enqueue_ready_takes()

    def run_pending(self) -> int:
        """Run what waits now, one job after the other, in this thread.

        For `--once` and the tests. Returns how many jobs ran.
        """
        self.register()
        count = 0
        try:
            while True:
                if self.analyses:
                    self.upkeep()
                task = self.next_task()
                if task is None:
                    return count
                task()
                count += 1
        finally:
            Worker.objects.filter(name=self.name).delete()

    # -- the loop -----------------------------------------------------------

    def _start(self, task: Callable[[], None]) -> None:
        def _run() -> None:
            try:
                task()
            except Exception:
                logger.exception(
                    "Worker %s: a job failed outside its own care", self.name
                )
            finally:
                connection.close()

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        self._threads.append(thread)

    def busy(self) -> int:
        """Return how many jobs run now."""
        self._threads = [thread for thread in self._threads if thread.is_alive()]
        return len(self._threads)

    def stop(self, *_: Any) -> None:
        """Ask the loop to stop: SIGTERM and SIGINT land here."""
        self._stopping.set()

    def _every(self, what: str, seconds: float) -> bool:
        """Tell whether `what` is due, `seconds` after its last time."""
        now = time.monotonic()
        if now - self._last[what] < seconds:
            return False
        self._last[what] = now
        return True

    def _tick(self, lock: TextIO) -> None:
        """One turn of the loop: the upkeep due, then jobs for the free slots."""
        if self._every("beat", HEARTBEAT_EVERY):
            self.beat()
        if self._every("recover", RECOVER_EVERY):
            recover_orphans(alive=Worker.alive_names(), host=self.host)
        self.stop_cancelled()
        if self.follow_code and self._every("code", CODE_CHECK_EVERY):
            self._draining = self._draining or code_stamp() != self._stamp
        if self._draining:
            if not self.busy():
                self._start_over(lock)
            return
        if self.analyses and self._every("upkeep", UPKEEP_EVERY):
            self.upkeep()
        while self.busy() < self.slots:
            task = self.next_task()
            if task is None:
                break
            self._start(task)

    def _start_over(self, lock: TextIO) -> None:
        """Start the worker over on the new code: same name, same arguments."""
        logger.info("Worker %s: code changed, starting over", self.name)
        lock.close()
        connection.close()
        os.chdir(settings.BASE_DIR)
        os.execv(sys.executable, [sys.executable, *sys.argv])

    def run_forever(self, *, poll: float = POLL_SECONDS) -> None:
        """Take and run jobs until stopped.

        Following its code, the worker stops taking jobs once the code
        changed, and starts over on it when its last job ended.
        """
        lock = take_lock(self.name)
        if lock is None:
            raise WorkerError(f"A worker named {self.name!r} runs already here.")
        if self.analyses:
            os.environ.setdefault("OMP_NUM_THREADS", "4")
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        self.register()
        logger.info(
            "Worker %s takes %s, %s at once", self.name, sorted(self.kinds), self.slots
        )
        self._stamp = code_stamp() if self.follow_code else 0.0
        self._last = {"beat": 0.0, "recover": 0.0, "upkeep": 0.0}
        self._last["code"] = time.monotonic()
        self._draining = False
        try:
            while not self._stopping.is_set():
                close_old_connections()
                self._tick(lock)
                self._stopping.wait(poll)
        finally:
            with contextlib.suppress(Exception):
                self.unregister()
            lock.close()
            logger.info("Worker %s stopped", self.name)
