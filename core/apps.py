"""App config for core."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from typing import Any

from django.apps import AppConfig
from django.conf import settings

logger = logging.getLogger(__name__)

#: How often the development server checks that its workers run, in seconds.
WORKER_WATCH_EVERY = 15.0


def worker_command(spec: dict[str, Any]) -> list[str]:
    """Return the command starting a worker of `settings.LOCAL_WORKERS`."""
    command = [
        sys.executable,
        "manage.py",
        "worker",
        "--name",
        str(spec["name"]),
        "--kinds",
        str(spec.get("kinds", "all")),
        "--slots",
        str(spec.get("slots", 1)),
        "--follow-code",
    ]
    if spec.get("nice"):
        command += ["--nice", str(spec["nice"])]
    return command


def _start_worker_if_missing(spec: dict[str, Any]) -> bool:
    """Start one of the server's workers, detached, unless it runs.

    Detached: it outlives the server's reloads, so they never cut a render
    off; it follows the code by itself (`--follow-code`).
    """
    from core.utils.workers import take_lock

    lock = take_lock(str(spec["name"]))
    if lock is None:
        return False
    lock.close()
    log = settings.BASE_DIR / "tmp" / f"worker-{spec['name']}.log"
    log.parent.mkdir(exist_ok=True)
    with log.open("a") as out:
        subprocess.Popen(
            worker_command(spec),
            cwd=str(settings.BASE_DIR),
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    return True


def _watch_workers() -> None:
    """Keep the server's workers running, as long as the server runs."""
    while True:
        for spec in settings.LOCAL_WORKERS:
            try:
                if _start_worker_if_missing(spec):
                    logger.info("Worker %s started.", spec["name"])
            except Exception:
                logger.exception("Could not start the worker %s", spec.get("name"))
        time.sleep(WORKER_WATCH_EVERY)


class CoreConfig(AppConfig):
    """Core app config."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self) -> None:
        """Start the development server's background work: disk checks, workers.

        Only in the process that serves: `runserver`'s child, the one its
        autoreloader restarts. A deployment runs them as services of their
        own (`manage.py worker`, `manage.py scheduler`).
        """
        if "runserver" not in sys.argv:
            return
        if os.environ.get("RUN_MAIN") != "true":
            return
        if os.environ.get("SKIP_DISK_CHECK") != "1":
            from core.utils.disk_check import start_scheduler

            start_scheduler()
        if os.environ.get("SKIP_UPLOAD_RESUME") != "1":
            from core.tasks import run_async_task
            from core.utils.rush_upload import resume_transfers

            # Uploads a restart cut off on their way to the NAS go on.
            run_async_task(resume_transfers)
        if not settings.WORKERS_AUTOSTART:
            return
        threading.Thread(target=_watch_workers, daemon=True).start()
