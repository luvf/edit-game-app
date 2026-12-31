"""Management command comparing every video file with the disk, now."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from core.models.disk_check import DiskCheck
from core.utils.disk_check import run_disk_check


class Command(BaseCommand):
    """Record which video files are on disk, and every tournament folder's files.

    The server does this every week, and at start after a week without;
    this runs it now, after files were moved or deleted by hand for instance. Only looks: a stale
    path is repaired by `check_video_files`.
    """

    help = (
        "Compare every video file with the disk and record which are there, "
        "as the pages show them (run every week otherwise)."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        """Run a pass and report what it found."""
        _ = args, options
        check = run_disk_check(DiskCheck.Trigger.COMMAND)
        if check is None:
            raise CommandError("A check is already running.")
        seconds = (check.finished_at - check.started_at).total_seconds()  # type: ignore[operator]
        self.stdout.write(
            f"{check.checked} file(s) checked in {seconds:.1f} s: "
            f"{check.present} present, {check.missing} missing; "
            f"{check.appeared} back, {check.disappeared} gone.\n"
            f"{check.folders} tournament folder(s) walked: "
            f"{check.folder_files} file(s)."
        )
        if check.skipped or check.unreachable:
            self.stdout.write(
                self.style.WARNING(
                    f"{check.skipped} file(s) left as they were:\n"
                    f"{check.unreachable.strip()}"
                )
            )
        if check.error:
            raise CommandError(f"Check interrupted: {check.error}")
        self.stdout.write(self.style.SUCCESS("File states up to date."))
