"""Run the periodic upkeep the development server runs in its own threads.

    manage.py scheduler

The disk check (at start if the last is a week old, then every week), the
hourly cleanup of the upload staging folder, and the uploads a restart cut
off on their way to the storage. A deployment runs it as one service of its
own, beside the web server: a web server may run several processes, and
each would check the disk.
"""

from __future__ import annotations

import signal
import threading
from typing import Any

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    """Run the upkeep until stopped."""

    help = __doc__

    def handle(self, *args: Any, **options: Any) -> None:
        """Start the upkeep, then wait for SIGTERM."""
        from core.tasks import run_async_task
        from core.utils.disk_check import start_scheduler
        from core.utils.rush_upload import resume_transfers

        _ = args, options
        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        start_scheduler()
        run_async_task(resume_transfers)
        self.stdout.write(self.style.SUCCESS("Scheduler started."))
        stop.wait()
        self.stdout.write("Scheduler stopped.")
