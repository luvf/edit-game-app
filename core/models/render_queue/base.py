"""Base render queue item: lifecycle management shared by all job types."""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import shutil
import signal
import subprocess
import time
from typing import TYPE_CHECKING, Any, ClassVar

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.core.validators import MaxValueValidator
from django.db import models
from django.utils.translation import gettext_lazy

if TYPE_CHECKING:
    from collections.abc import Iterator

    from core.models.cut import Cut
    from core.models.game import Game

logger = logging.getLogger(__name__)


#: The priority of a job launched by hand: ahead of every default one.
LAUNCHED_PRIORITY = 1
#: The priority of a job whose type has no default of its own.
NORMAL_PRIORITY = 3


@functools.cache
def _can_limit_memory() -> bool:
    """Tell whether `systemd-run --user` can start a scope on this machine."""
    if shutil.which("systemd-run") is None:
        return False
    try:
        probe = subprocess.run(
            ["systemd-run", "--user", "--scope", "--quiet", "true"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def with_memory_limit(command: list[str]) -> list[str]:
    """Wrap `command` in a systemd scope that caps its memory, if one is set.

    `JOB_MEMORY_MAX` (e.g. `16G`) is the most RAM one job's process may use:
    past it the kernel stops that process alone, instead of the machine
    swapping until it freezes. The scope runs the command in place, so the pid
    the row keeps is still the program's. Where systemd is not there (Docker:
    use the container's own memory limit) the command is left as it is.
    """
    limit = getattr(settings, "JOB_MEMORY_MAX", "")
    if not limit or not _can_limit_memory():
        return command
    return [
        "systemd-run",
        "--user",
        "--scope",
        "--quiet",
        "-p",
        f"MemoryMax={limit}",
        "-p",
        "MemorySwapMax=0",
        *command,
    ]


class RenderQueueItemBase(models.Model):
    """Concrete base for all render queue items (multi-table inheritance root)."""

    class JobType(models.TextChoices):
        """Job types for queue items."""

        CUT_RENDER = "CUT_RENDER", "cut_render"
        GAME_PROXY = "GAME_PROXY", "game_proxy"
        GEN_CUT = "GEN_CUT", "gen_cut"
        GAME_ARCHIVE = "GAME_ARCHIVE", "game_archive"
        ML_CUT = "ML_CUT", "ml_cut"
        UPLOAD = "UPLOAD", "upload"

    class Status(models.TextChoices):
        """Status values for queue items."""

        CREATED = "CREATED", gettext_lazy("created")
        WAITING = "WAITING", gettext_lazy("waiting")
        RUNNING = "RUNNING", gettext_lazy("running")
        DONE = "DONE", gettext_lazy("done")
        FAILED = "FAILED", gettext_lazy("failed")

    job_type = models.CharField(
        max_length=20, choices=JobType.choices, default=JobType.CUT_RENDER
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.CREATED
    )
    #: 0 passes first, 5 last; jobs of one priority run in creation order.
    #: Left empty, a new job takes its type's default from `DEFAULT_PRIORITIES`.
    priority = models.PositiveSmallIntegerField(
        default=None,
        validators=[MaxValueValidator(5)],
        help_text=gettext_lazy(
            "0 goes first, 5 last. 0 is kept for a choice of the user."
        ),
    )
    #: A job that must be done before this one is taken: an upload waits for
    #: its render. If that one is cleared from the queue, this one goes on.
    waits_for = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="waited_by",
    )
    pid = models.IntegerField(null=True, blank=True)
    #: The worker running it (`core.models.worker.Worker.name`), while it runs.
    worker = models.CharField(max_length=100, blank=True, default="")
    #: Asked to stop and start over: its worker does it, on its own machine.
    cancel_requested = models.BooleanField(default=False)
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(blank=True, null=True)
    finished_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        """Model metadata."""

        db_table = "game_edit_render_queue"
        ordering: ClassVar[list[str]] = ["created_at"]

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Give a new job its type's default priority, unless one was set."""
        if self.priority is None:
            self.priority = DEFAULT_PRIORITIES.get(self.job_type, NORMAL_PRIORITY)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        """To string representation."""
        if self.job_type in (self.JobType.GAME_PROXY, self.JobType.GAME_ARCHIVE):
            label = self.game.name if self.game else "unknown game"
        elif self.job_type in (self.JobType.CUT_RENDER, self.JobType.GEN_CUT):
            label = self.cut.name if self.cut else "unknown cut"
        else:
            label = f"job {self.pk}"
        return f"{label} [{self.status}]"

    @property
    def command_parameters(self) -> str:
        """Return command parameters for the render queue item."""
        return ""

    @property
    def cut(self) -> Cut | None:
        """Return the associated cut, if any."""
        try:
            return self.renderqueueitemffmpeg.renderqueueitemcut.cut
        except ObjectDoesNotExist:
            pass
        try:
            return self.renderqueueitemgencut.cut
        except ObjectDoesNotExist:
            pass
        try:
            return self.renderqueueitemmlcut.cut
        except ObjectDoesNotExist:
            return None

    @property
    def game(self) -> Game | None:
        """Return the associated game, if any."""
        if self.cut:
            try:
                return self.cut.game
            except ObjectDoesNotExist:
                return None
        try:
            return self.renderqueueitemffmpeg.renderqueueitemproxy.game
        except ObjectDoesNotExist:
            pass
        try:
            return self.renderqueueitemffmpeg.renderqueueitemarchive.game
        except ObjectDoesNotExist:
            return None

    @property
    def metadata(self) -> str:
        """Return metadata for this queue item, if any."""
        return ""

    def concrete(self) -> RenderQueueItemBase:
        """Return the concrete queue item instance for this row."""
        from core.models.render_queue.ffmpeg import (
            RenderQueueItemArchive,
            RenderQueueItemCut,
            RenderQueueItemProxy,
        )
        from core.models.render_queue.gen_cut import RenderQueueItemGenCut
        from core.models.render_queue.ml_cut import RenderQueueItemMlCut
        from core.models.render_queue.upload import RenderQueueItemYouTubeUpload

        if self.job_type == self.JobType.CUT_RENDER:
            return RenderQueueItemCut.objects.get(pk=self.pk)
        if self.job_type == self.JobType.GAME_PROXY:
            return RenderQueueItemProxy.objects.get(pk=self.pk)
        if self.job_type == self.JobType.GEN_CUT:
            return RenderQueueItemGenCut.objects.get(pk=self.pk)
        if self.job_type == self.JobType.GAME_ARCHIVE:
            return RenderQueueItemArchive.objects.get(pk=self.pk)
        if self.job_type == self.JobType.ML_CUT:
            return RenderQueueItemMlCut.objects.get(pk=self.pk)
        if self.job_type == self.JobType.UPLOAD:
            return RenderQueueItemYouTubeUpload.objects.get(pk=self.pk)
        raise ValueError(f"Unsupported job type: {self.job_type}")

    def run(self) -> None:
        """Execute this queue item; subclasses override `_execute`."""
        with contextlib.suppress(OSError):
            self.load_at_start = os.getloadavg()[0]
        self._execute()

    @property
    def load_at_start(self) -> float | None:
        """The 1-minute load average when this run started, for the job log."""
        return self.__dict__.get("_load_at_start")

    @load_at_start.setter
    def load_at_start(self, value: float | None) -> None:
        self.__dict__["_load_at_start"] = value

    @property
    def step_seconds(self) -> dict[str, float]:
        """How long each step of this run took, for the job log.

        Kept on the instance only: the steps are the job log's business, and
        a queue row is gone once the job is cleared.
        """
        steps: dict[str, float] = self.__dict__.setdefault("_step_seconds", {})
        return steps

    @contextlib.contextmanager
    def timed(self, step: str) -> Iterator[None]:
        """Time a step of the run, even one that fails, in `step_seconds`."""
        started = time.monotonic()
        try:
            yield
        finally:
            self.step_seconds[step] = (
                self.step_seconds.get(step, 0.0) + time.monotonic() - started
            )

    def log_details(self) -> dict[str, Any]:
        """Return what the job log keeps of this job beyond the common fields.

        Read once the job has ended, so it may use what the run left behind.
        """
        return {}

    def _execute(self) -> None:
        """Concrete subclasses must implement the actual work."""
        raise NotImplementedError("Use a concrete queue item type.")

    def _run_subprocess(self, command: list[str]) -> None:
        """Run a subprocess command while tracking its pid on the row."""
        try:
            process = subprocess.Popen(
                with_memory_limit(command),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError as exc:
            logger.exception(
                "Failed to spawn subprocess for render queue item %s "
                "(errno=%s, strerror=%s). Command: %s",
                self.pk,
                exc.errno,
                exc.strerror,
                " ".join(command),
            )
            raise OSError(
                exc.errno,
                f"{exc.strerror} while spawning: {' '.join(command)}",
            ) from exc
        self.pid = process.pid
        self.save(update_fields=["pid"])
        stdout, stderr = process.communicate()

        returncode = process.returncode
        self.pid = None
        self.save(update_fields=["pid", "error"])
        if returncode != 0:
            details = (stderr or stdout or "").strip()
            if details:
                raise RuntimeError(f"command failed (code {returncode}): {details}")
            if returncode in (-signal.SIGKILL, 128 + signal.SIGKILL):
                raise RuntimeError(
                    f"command killed (code {returncode}): it most likely went "
                    f"past its memory limit ({getattr(settings, 'JOB_MEMORY_MAX', '') or 'none'})."
                )
            raise RuntimeError(f"command failed with code {returncode}.")

    def reset(self) -> None:
        """Put the job back in the queue, to start over.

        A job a worker runs is only flagged: that worker, maybe on another
        machine, stops its process and puts it back (`requeue`).
        """
        if self.status == self.Status.RUNNING and self.worker:
            self.cancel_requested = True
            RenderQueueItemBase.objects.filter(pk=self.pk).update(cancel_requested=True)
            return
        self.requeue()

    def requeue(self, *, kill: bool = True) -> None:
        """Put the job back in the queue now, stopping its process if asked.

        Only the worker that runs the job, or one that finds it orphaned on
        its own machine, may kill its process: a pid means nothing elsewhere.
        """
        if self.pid and kill:
            self.terminate_pid(self.pid)
        self.pid = None
        self.status = self.Status.CREATED
        self.started_at = None
        self.finished_at = None
        self.error = ""
        self.worker = ""
        self.cancel_requested = False
        self.save(
            update_fields=[
                "status",
                "started_at",
                "finished_at",
                "error",
                "pid",
                "worker",
                "cancel_requested",
            ]
        )

    @staticmethod
    def terminate_pid(pid: int) -> None:
        """Terminate a process by pid."""
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        time.sleep(0.2)
        try:
            os.kill(pid, 0)
        except OSError:
            return
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return

    def run_now(self) -> None:
        """Queue the job for the worker to execute, ahead of the default ones.

        Launching it by hand raises it to :data:`LAUNCHED_PRIORITY`; a job
        already at 0 keeps it, since 0 is the user's own choice.
        """
        if self.status == self.Status.RUNNING:
            raise ValueError("Job already running")
        self.status = self.Status.WAITING
        self.priority = min(self.priority, LAUNCHED_PRIORITY)
        self.started_at = None
        self.finished_at = None
        self.error = ""
        self.save(
            update_fields=["status", "priority", "started_at", "finished_at", "error"]
        )
        # Launched by hand: show the command it will run as things stand now.
        try:
            self.concrete().refresh_command()
        except Exception:
            logger.exception("Could not refresh the command of job %s", self.pk)

    def refresh_command(self) -> None:
        """Store the command the job would run now; only ffmpeg jobs have one."""

    def delete(
        self,
        using: Any | None = None,
        keep_parents: bool = False,  # noqa: FBT001, FBT002
    ) -> tuple[int, dict[str, int]]:
        """Default delete; ffmpeg subclass overrides to clean tmp files."""
        return super().delete(using=using, keep_parents=keep_parents)


#: Default priority of a new job, by type. Cuts to review come first, then
#: renders and proxies (YouTube and test renders alike), archives last.
DEFAULT_PRIORITIES: dict[str, int] = {
    RenderQueueItemBase.JobType.ML_CUT: 2,
    RenderQueueItemBase.JobType.GEN_CUT: 2,
    RenderQueueItemBase.JobType.CUT_RENDER: NORMAL_PRIORITY,
    RenderQueueItemBase.JobType.GAME_PROXY: NORMAL_PRIORITY,
    RenderQueueItemBase.JobType.GAME_ARCHIVE: 4,
    RenderQueueItemBase.JobType.UPLOAD: NORMAL_PRIORITY,
}
