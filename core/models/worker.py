"""The workers alive: who runs the queued jobs, from which machine.

A worker (`manage.py worker`) takes the kinds of jobs it was started with,
up to its number of slots at once. It writes itself here when it starts and
touches its row while it lives: a job claimed by a worker silent for longer
than `STALE_AFTER` is an orphan, queued again by any other worker. Workers
can run on several machines; this table is what they share.
"""

from __future__ import annotations

from datetime import timedelta
from typing import ClassVar

from django.db import models
from django.utils import timezone

#: How often a worker touches its row, in seconds.
HEARTBEAT_EVERY = 10
#: A worker silent for this long is gone: its jobs are queued again.
STALE_AFTER = timedelta(seconds=60)


class Worker(models.Model):
    """One running worker process."""

    #: Unique among the workers: the jobs it claims carry it.
    name = models.CharField(max_length=100, unique=True)
    #: The machine it runs on: only there can its job processes be stopped.
    host = models.CharField(max_length=255)
    pid = models.IntegerField()
    #: The kinds of jobs it takes (`core.utils.workers.KINDS`).
    kinds = models.JSONField(default=list)
    slots = models.PositiveSmallIntegerField(default=1)
    started_at = models.DateTimeField(default=timezone.now)
    seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        """Model metadata."""

        db_table = "game_edit_worker"
        ordering: ClassVar[list[str]] = ["name"]

    def __str__(self) -> str:
        """To string representation."""
        return f"{self.name} on {self.host}"

    @classmethod
    def alive_names(cls) -> set[str]:
        """Return the names of the workers seen lately."""
        since = timezone.now() - STALE_AFTER
        return set(
            cls.objects.filter(seen_at__gte=since).values_list("name", flat=True)
        )
