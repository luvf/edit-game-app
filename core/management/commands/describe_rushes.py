"""Fingerprint and probe the recorded rushes, and list the duplicates.

The first pass over every rush, by hand: about 2 MB read per file, plus the
index ffprobe reads, so a few dozen minutes for every rush on the NAS. The
weekly disk check then reads the new ones only.

    manage.py describe_rushes                   # every rush not read yet
    manage.py describe_rushes --tournament 12   # one tournament
    manage.py describe_rushes --limit 50        # a few, to try
    manage.py describe_rushes --retry-errors    # also those that failed
    manage.py describe_rushes --duplicates      # list the duplicates found
    manage.py describe_rushes --confirm         # full SHA-256 of duplicates
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand

from core.utils.rush_fingerprint import (
    describe,
    duplicate_groups,
    full_sha256,
    undescribed_rushes,
)

if TYPE_CHECKING:
    from django.core.management.base import CommandParser


class Command(BaseCommand):
    """Fingerprint and probe the rushes not read yet."""

    help = __doc__

    def add_arguments(self, parser: CommandParser) -> None:
        """Declare the options."""
        parser.add_argument("--tournament", type=int, action="append")
        parser.add_argument("--limit", type=int, default=0)
        parser.add_argument("--retry-errors", action="store_true")
        parser.add_argument(
            "--duplicates",
            action="store_true",
            help="list the duplicates found, without reading anything",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="full fingerprint of the duplicates (reads each file whole)",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Run the pass, or list or confirm the duplicates."""
        _ = args
        if options["duplicates"] or options["confirm"]:
            self._duplicates(confirm=options["confirm"])
            return
        rows = undescribed_rushes(options["tournament"])
        if not options["retry_errors"]:
            rows = [row for row in rows if not row.describe_error]
        if options["limit"]:
            rows = rows[: options["limit"]]
        started = time.monotonic()
        failed = 0
        for index, row in enumerate(rows, start=1):
            describe(row)
            if row.describe_error:
                failed += 1
                self.stderr.write(f"  {row.path} : {row.describe_error}")
            if index % 25 == 0 or index == len(rows):
                elapsed = time.monotonic() - started
                self.stdout.write(
                    f"{index}/{len(rows)} rushes read, {failed} failed, "
                    f"{elapsed / 60:.1f} min"
                )
        if not rows:
            self.stdout.write("No rush to read.")

    def _duplicates(self, *, confirm: bool) -> None:
        groups = duplicate_groups()
        if not groups:
            self.stdout.write("No duplicate.")
            return
        for group in groups:
            self.stdout.write(f"{group[0].size / 1e9:.2f} GB, {len(group)} copies:")
            for record in group:
                if confirm and not record.full_sha256:
                    try:
                        record.full_sha256 = full_sha256(Path(record.path))
                    except OSError as exc:
                        self.stderr.write(f"  {record.path}: {exc}")
                    else:
                        record.save(update_fields=["full_sha256"])
                self.stdout.write(
                    f"  {record.tournament.name} | {record.path}"
                    + (f" | {record.full_sha256[:12]}" if record.full_sha256 else "")
                )
            hashes = {record.full_sha256 for record in group}
            if confirm and "" not in hashes:
                verdict = "identical" if len(hashes) == 1 else "DIFFERENT"
                self.stdout.write(f"  -> contents {verdict}")
