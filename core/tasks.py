"""The render queue's jobs: how a worker claims one and runs it.

The loop around them, its kinds of jobs and its slots, is the worker's
(`core.utils.workers`, `manage.py worker`).
"""

from __future__ import annotations

import importlib
import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from django.db.models import Q
from django.utils import timezone

from core.models.job_log import JobLog
from core.models.render_queue.base import RenderQueueItemBase as RenderQueueItem

if TYPE_CHECKING:
    from collections.abc import Callable, Collection


logger = logging.getLogger(__name__)

Status = RenderQueueItem.Status
#: The statuses of a job waiting for a worker.
QUEUED = (Status.CREATED, Status.WAITING)


def run_async_task(
    task: str | Callable[..., object], *args: object, **kwargs: object
) -> threading.Thread:
    """Run a task in a background thread without external queues."""
    if isinstance(task, str):
        module_path, _, attr_name = task.rpartition(".")
        if not module_path:
            raise ValueError("Task path must be in the form 'module.callable'.")
        module = importlib.import_module(module_path)
        func = getattr(module, attr_name)
    else:
        func = task

    def _runner() -> None:
        try:
            func(*args, **kwargs)
        except Exception:
            logger.exception("Background task failed: %s", task)

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    return thread


#: What a job's own process can be: a job's pid is only killed when it is
#: still one of these, never a process that got its number since.
JOB_PROGRAMS = ("ffmpeg", "game_autoedit")


def is_job_process(pid: int) -> bool:
    """Tell whether `pid`, on this machine, is still a render job's process."""
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
    except OSError:
        return False
    return any(program.encode() in cmdline for program in JOB_PROGRAMS)


def next_render_item(job_types: Collection[str]) -> RenderQueueItem | None:
    """Return the job of these types a worker would take next, without taking it."""
    return (
        RenderQueueItem.objects.filter(status__in=QUEUED, job_type__in=job_types)
        # A job waiting for another one is taken once that one is done.
        .filter(Q(waits_for__isnull=True) | Q(waits_for__status=Status.DONE))
        # The lowest priority first, then the oldest of it.
        .order_by("priority", "created_at", "pk")
        .first()
    )


def claim_render_item(
    job_types: Collection[str], worker: str, *, tries: int = 5
) -> RenderQueueItem | None:
    """Take the next job of these types for `worker`, or None when none waits.

    The status flips in one conditional update: of two workers after the same
    job, one gets it, the other tries the next one. Portable to every
    database, SQLite included.
    """
    for _ in range(tries):
        item = next_render_item(job_types)
        if item is None:
            return None
        claimed = RenderQueueItem.objects.filter(pk=item.pk, status__in=QUEUED).update(
            status=Status.RUNNING,
            started_at=timezone.now(),
            worker=worker,
            cancel_requested=False,
        )
        if claimed:
            item.refresh_from_db()
            return item
    return None


def fail_waiting_jobs(failed: RenderQueueItem) -> int:
    """Fail the jobs that waited for `failed`: it will never be done.

    An upload behind a render that failed would otherwise wait for ever. Ask
    for the render again, then for its upload again.
    """
    return RenderQueueItem.objects.filter(waits_for=failed, status__in=QUEUED).update(
        status=Status.FAILED,
        error=f"The job it waited for (#{failed.pk}) failed.",
        finished_at=timezone.now(),
    )


def run_claimed_render_item(item: RenderQueueItem) -> None:
    """Execute a claimed job, record how it ended and log it.

    The ending is only written while the job is still this worker's: one
    asked to start over (`cancel_requested`) goes back in the queue, and one
    another worker took back meanwhile is left alone.
    """
    # The bare row until the concrete one is read: a job whose concrete row
    # cannot be read is marked failed, and logged, like any other.
    concrete = item
    error = ""
    try:
        concrete = item.concrete()
        concrete.run()
    except Exception as exc:
        logger.exception("Render queue item %s failed", item.pk)
        error = str(exc)

    mine = RenderQueueItem.objects.filter(
        pk=item.pk, status=Status.RUNNING, worker=item.worker
    )
    current = mine.first()
    if current is None:
        return
    if current.cancel_requested:
        current.requeue(kill=False)
        return
    updated = mine.update(
        status=Status.FAILED if error else Status.DONE,
        error=error,
        finished_at=timezone.now(),
    )
    if updated:
        if error:
            fail_waiting_jobs(item)
        JobLog.record(concrete, ok=not error, error=error)
