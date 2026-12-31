"""Run a worker: it takes the queued jobs of its kinds and runs them.

    manage.py worker                              # every kind, one at a time
    manage.py worker --kinds gpu                  # ML cuts and card analysis
    manage.py worker --kinds encode --slots 2     # renders, proxies, archives
    manage.py worker --kinds ml_cut,analysis      # kinds one by one
    manage.py worker --once                       # what waits now, then stop

See `core.utils.workers` for the kinds, the lanes and how workers share the
queue.
"""

from __future__ import annotations

import contextlib
import os
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandError

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    """Run a worker."""

    help = __doc__

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the options."""
        parser.add_argument(
            "--kinds",
            default="all",
            help="Kinds of jobs, or lanes (all, gpu, encode, render), comma separated.",
        )
        parser.add_argument(
            "--slots", type=int, default=1, help="How many jobs run at once."
        )
        parser.add_argument(
            "--name",
            default="",
            help="Unique among the workers; defaults to the machine and the kinds.",
        )
        parser.add_argument(
            "--nice", type=int, default=0, help="How much lower than others it runs."
        )
        parser.add_argument(
            "--follow-code",
            action="store_true",
            help="Start over on the new code once idle, when the code changes.",
        )
        parser.add_argument(
            "--once", action="store_true", help="Run what waits now, then stop."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Start the worker."""
        from core.utils.workers import WorkerError, WorkerProcess, parse_kinds

        _ = args
        if options["nice"]:
            with contextlib.suppress(OSError):
                os.nice(options["nice"])
        try:
            worker = WorkerProcess(
                kinds=parse_kinds(options["kinds"]),
                slots=options["slots"],
                name=options["name"],
                follow_code=options["follow_code"],
            )
            if options["once"]:
                count = worker.run_pending()
                self.stdout.write(f"{count} job(s) run.")
                return
            self.stdout.write(
                self.style.SUCCESS(
                    f"Worker {worker.name}: {', '.join(sorted(worker.kinds))}, "
                    f"{worker.slots} at once."
                )
            )
            worker.run_forever()
        except WorkerError as exc:
            raise CommandError(str(exc)) from exc
