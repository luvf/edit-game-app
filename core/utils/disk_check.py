"""Bring the recorded disk state of every video file up to date.

The pages read `VideoFile.on_disk` rather than the disk: most files live on
the NAS, and looking at each of them on every page load cost seconds. What
the app writes, moves or deletes it records as it goes; this pass catches
the rest, a file deleted or moved by hand, a drive swapped. It runs every
week, in the night from Saturday to Sunday; when the server starts, if the
last pass is more than a week old; and on demand
(`manage.py check_files_on_disk`).

A drive that does not answer must not make every file on it look deleted: a
root that cannot be listed, or that would lose most of its files at once, is
left as it was and reported.
"""

from __future__ import annotations

import contextlib
import logging
import os
import queue
import threading
import time
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from django.db import close_old_connections, transaction
from django.utils import timezone

from core.models.disk_check import DiskCheck, TournamentFile
from core.models.video import VideoFile, file_size
from core.utils.rush_upload import drop_stale_uploads

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from datetime import datetime

logger = logging.getLogger(__name__)

#: Seconds a drive gets to list its root, then to answer each file. The NAS
#: mount gives up after 30 s; a stuck one would hang forever otherwise.
TIMEOUT = 20
#: Seconds a tournament folder gets to be walked whole.
WALK_TIMEOUT = 300
#: Files looked at together: a network stat mostly waits.
WORKERS = 8
#: The weekly pass: Sunday at 3 a.m., Paris time, the night from Saturday.
WEEKLY_ZONE = ZoneInfo("Europe/Paris")
WEEKLY_WEEKDAY = 6
WEEKLY_HOUR = 3
#: A server starting more than this long after the last pass runs one.
STARTUP_AFTER = timedelta(days=7)
#: A pass this recent, run by hand say, stands for the weekly one.
RECENT_ENOUGH = timedelta(days=1)
#: A root losing more than this share of its present files at once, and at
#: least `MASS_LOSS_MIN` of them, is taken for a drive gone wrong, not for
#: files deleted.
MASS_LOSS_SHARE = 0.5
MASS_LOSS_MIN = 20
#: A pass started this long ago and never finished is taken as dead.
STALE_RUN = timedelta(hours=1)

_running = threading.Lock()


def root_of(path: str) -> str:
    """Return the drive a path lives on: `/mnt/<name>`, else its top folder."""
    parts = Path(path).parts
    depth = 3 if parts[:2] == ("/", "mnt") else 2
    return str(Path(*parts[:depth]))


def _within(func: Callable[[], object], timeout: float) -> tuple[bool, object]:
    """Run `func` in a thread of its own; (False, None) if it does not return.

    The thread is a daemon: a stat stuck on a dead mount cannot be
    interrupted, and must not keep the process alive either.
    """
    outcome: queue.Queue[tuple[bool, object]] = queue.Queue()

    def _run() -> None:
        try:
            outcome.put((True, func()))
        except Exception as exc:
            outcome.put((False, exc))

    threading.Thread(target=_run, daemon=True).start()
    try:
        return outcome.get(timeout=timeout)
    except queue.Empty:
        return False, None


def root_answers(root: str) -> bool:
    """Tell whether a drive can be listed in time and holds something.

    An unmounted share often shows as an empty folder: that is no answer.
    """
    done, entries = _within(lambda: os.listdir(root), TIMEOUT)
    return done and bool(entries)


def in_parallel[K, R](
    func: Callable[[K], R], keys: Iterable[K], timeout: float
) -> tuple[dict[K, tuple[bool, R | Exception]], set[K]]:
    """Run `func` on each key in a few daemon threads.

    Returns, per key answered, (True, result) or (False, the exception), and
    the keys left unanswered: once none answers for `timeout` seconds, the
    rest is given up on. A thread stuck on a dead mount cannot be stopped;
    being a daemon, it does not keep the process alive.
    """
    keys = list(dict.fromkeys(keys))
    todo: queue.Queue[K] = queue.Queue()
    for key in keys:
        todo.put(key)
    answers: queue.Queue[tuple[K, tuple[bool, R | Exception]]] = queue.Queue()

    def _work() -> None:
        while True:
            try:
                key = todo.get_nowait()
            except queue.Empty:
                return
            try:
                answers.put((key, (True, func(key))))
            except Exception as exc:
                answers.put((key, (False, exc)))

    for _ in range(min(WORKERS, len(keys))):
        threading.Thread(target=_work, daemon=True).start()
    results: dict[K, tuple[bool, R | Exception]] = {}
    while len(results) < len(keys):
        try:
            key, outcome = answers.get(timeout=timeout)
        except queue.Empty:
            break
        results[key] = outcome
    with todo.mutex:
        todo.queue.clear()
    return results, set(keys) - results.keys()


def sizes_of(paths: Sequence[str]) -> tuple[dict[str, int | None], set[str]]:
    """Return the size of each file (None when absent) and those not answered."""
    results, unanswered = in_parallel(file_size, paths, TIMEOUT)
    sizes = {path: value for path, (_, value) in results.items()}
    return sizes, unanswered  # type: ignore[return-value]


def walk_folder(folder: str) -> dict[str, int]:
    """Return every file under `folder` with its size; empty when it is not there.

    Links are not followed: a link to a file elsewhere takes no room here.
    A folder that cannot be read raises, rather than look empty: its files
    are not gone for it.
    """
    found: dict[str, int] = {}
    pending = [folder]
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as listing:
                entries = list(listing)
        except FileNotFoundError:
            if current == folder:
                return {}
            continue  # removed while walking
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                pending.append(entry.path)
            elif entry.is_file(follow_symlinks=False):
                with contextlib.suppress(FileNotFoundError):
                    found[entry.path] = entry.stat(follow_symlinks=False).st_size
    return found


def _check_root(
    root: str, files: list[VideoFile], check: DiskCheck, now: datetime
) -> list[VideoFile]:
    """Look at one drive's files; return those to save, count into `check`."""
    if not root_answers(root):
        check.skipped += len(files)
        check.unreachable += f"{root}: not answering\n"
        return []
    sizes, unanswered = sizes_of([f.path for f in files])
    if unanswered:
        check.unreachable += f"{root}: {len(unanswered)} file(s) without an answer\n"
    answered = [f for f in files if f.path not in unanswered]
    lost = [f for f in answered if f.on_disk and sizes[f.path] is None]
    was_present = sum(1 for f in answered if f.on_disk)
    if len(lost) >= MASS_LOSS_MIN and len(lost) > MASS_LOSS_SHARE * was_present:
        check.skipped += len(files)
        check.unreachable += (
            f"{root}: {len(lost)} file(s) of {was_present} would have vanished "
            "at once, nothing was changed\n"
        )
        return []
    check.skipped += len(unanswered)
    for video_file in answered:
        size = sizes[video_file.path]
        present = size is not None
        check.checked += 1
        check.present += int(present)
        check.missing += int(not present)
        check.appeared += int(present and not video_file.on_disk)
        check.disappeared += int(video_file.on_disk and not present)
        video_file.on_disk = present
        if size is not None:
            video_file.size = size
        video_file.checked_at = now
    return answered


def run_disk_check(
    trigger: str = DiskCheck.Trigger.COMMAND, *, server: str = ""
) -> DiskCheck | None:
    """Compare every video file with the disk and record what was found.

    Returns the logged pass, or None when another one is already running.
    """
    if not _running.acquire(blocking=False):
        return None
    try:
        recent = timezone.now() - STALE_RUN
        if DiskCheck.objects.filter(
            finished_at__isnull=True, started_at__gte=recent
        ).exists():
            return None
        check = DiskCheck.objects.create(
            trigger=trigger, server=server, started_at=timezone.now()
        )
        try:
            _run(check)
        except Exception as exc:
            logger.exception("Disk check %s failed", check.pk)
            check.error = repr(exc)
        check.finished_at = timezone.now()
        check.save()
        logger.info(
            "Disk check: %s files, %s present, %s missing, %s appeared, "
            "%s disappeared, %s skipped",
            check.checked,
            check.present,
            check.missing,
            check.appeared,
            check.disappeared,
            check.skipped,
        )
        return check
    finally:
        _running.release()


def _run(check: DiskCheck) -> None:
    by_root: dict[str, list[VideoFile]] = defaultdict(list)
    for video_file in VideoFile.objects.exclude(path="").only(
        "pk", "path", "on_disk", "size", "checked_at"
    ):
        by_root[root_of(video_file.path)].append(video_file)
    now = timezone.now()
    for root, files in sorted(by_root.items()):
        answered = _check_root(root, files, check, now)
        VideoFile.objects.bulk_update(
            answered, ["on_disk", "size", "checked_at"], batch_size=500
        )
    _check_folders(check, now)


def _check_folders(check: DiskCheck, now: datetime) -> None:
    """Walk every tournament folder and record its files with their size.

    A folder on a drive that does not answer, one that cannot be read whole,
    or one that would lose most of its files at once keeps what it had.
    """
    from core.models.tournament import Tournament

    folders = {t.pk: str(t.media_path) for t in Tournament.objects.all()}
    drives = {root_of(folder) for folder in folders.values()}
    answering = {drive for drive in drives if root_answers(drive)}
    for pk, folder in list(folders.items()):
        if root_of(folder) not in answering:
            check.unreachable += f"{folder}: its disk is not answering\n"
            del folders[pk]
    # Uploads given up on, in the local staging folder.
    drop_stale_uploads()

    results, unanswered = in_parallel(
        lambda pk: walk_folder(folders[pk]), folders, WALK_TIMEOUT
    )
    for pk in sorted(unanswered):
        check.unreachable += f"{folders[pk]}: not walked in time\n"
    for pk, (walked, files) in sorted(results.items()):
        if not walked:
            check.unreachable += f"{folders[pk]}: unreadable ({files})\n"
            continue
        assert isinstance(files, dict)
        if not _record_folder(pk, folders[pk], files, check, now):
            continue
        check.folders += 1
        check.folder_files += len(files)
    _describe_new_rushes(list(folders))


#: Rushes fingerprinted and probed per pass: a few new ones a day. The first
#: pass over every rush is `manage.py describe_rushes`, run by hand.
DESCRIBE_PER_PASS = 100


def _describe_new_rushes(tournaments: list[int]) -> None:
    """Fingerprint and probe the rushes not read yet, of reachable folders."""
    from core.utils.rush_fingerprint import describe, undescribed_rushes

    pending = [row for row in undescribed_rushes(tournaments) if not row.describe_error]
    for row in pending[:DESCRIBE_PER_PASS]:
        describe(row)


def _record_folder(
    tournament_pk: int,
    folder: str,
    files: dict[str, int],
    check: DiskCheck,
    now: datetime,
) -> bool:
    """Replace a tournament's recorded files with those just found."""
    recorded = {
        path: (pk, size)
        for path, pk, size in TournamentFile.objects.filter(
            tournament_id=tournament_pk
        ).values_list("path", "pk", "size")
    }
    lost = len(recorded.keys() - files.keys())
    if lost >= MASS_LOSS_MIN and lost > MASS_LOSS_SHARE * len(recorded):
        check.unreachable += (
            f"{folder}: {lost} file(s) of {len(recorded)} would have vanished "
            "at once, nothing was changed\n"
        )
        return False
    with transaction.atomic():
        TournamentFile.objects.filter(
            pk__in=[pk for path, (pk, _) in recorded.items() if path not in files]
        ).delete()
        TournamentFile.objects.bulk_create(
            [
                TournamentFile(
                    tournament_id=tournament_pk, path=path, size=size, seen_at=now
                )
                for path, size in files.items()
            ],
            update_conflicts=True,
            unique_fields=["path"],
            update_fields=["tournament", "size", "seen_at"],
            batch_size=500,
        )
        # A file whose size changed is another file: what was read in it,
        # its fingerprint first, no longer holds.
        resized = [
            pk
            for path, (pk, size) in recorded.items()
            if path in files and files[path] != size
        ]
        if resized:
            TournamentFile.objects.filter(pk__in=resized).update(
                **TournamentFile.description_defaults()
            )
    return True


def server_launch() -> str:
    """Name the running server launch, the same across its code reloads.

    Under `runserver`, the code runs in a child the autoreloader restarts on
    every edit; the parent lives as long as the server. Its pid and start
    time name the launch, even after the pid is reused.
    """
    parent = os.getppid()
    try:
        started = Path(f"/proc/{parent}/stat").read_text().rsplit(")", 1)[1]
        return f"{parent}-{started.split()[19]}"
    except (OSError, IndexError):
        return str(parent)


def next_weekly(after: datetime) -> datetime:
    """Return the first weekly slot strictly after `after`."""
    local = after.astimezone(WEEKLY_ZONE)
    slot = local.replace(hour=WEEKLY_HOUR, minute=0, second=0, microsecond=0)
    slot += timedelta(days=(WEEKLY_WEEKDAY - local.weekday()) % 7)
    if slot <= local:
        slot += timedelta(days=7)
    # Same zone: the days are added on the wall clock, across a time change.
    return slot


def _last_started() -> datetime | None:
    last = DiskCheck.objects.filter(finished_at__isnull=False).first()
    return last.started_at if last is not None else None


def run_startup_check(server: str) -> DiskCheck | None:
    """Run a pass at server start, if the last one is more than a week old.

    A code reload restarts the serving process: the pass it may have run
    makes the next start skip.
    """
    last = _last_started()
    if last is not None and timezone.now() - last < STARTUP_AFTER:
        return None
    return run_disk_check(DiskCheck.Trigger.STARTUP, server=server)


def run_weekly_check(now: datetime) -> DiskCheck | None:
    """Run the weekly pass, unless one ran less than a day ago."""
    last = _last_started()
    if last is not None and now - last < RECENT_ENOUGH:
        return None
    return run_disk_check(DiskCheck.Trigger.WEEKLY)


def _schedule(server: str, delay: float) -> None:
    time.sleep(delay)
    try:
        run_startup_check(server)
    except Exception:
        logger.exception("Startup disk check failed")
    slot = next_weekly(timezone.now())
    while True:
        try:
            # The staging folder is local: its leftovers go every hour.
            drop_stale_uploads()
            now = timezone.now()
            if now >= slot:
                run_weekly_check(now)
                slot = next_weekly(timezone.now())
        except Exception:
            logger.exception("Weekly disk check failed")
        finally:
            close_old_connections()
        # Woken every hour at most, so that a machine back from sleep does
        # not oversleep the slot; never more than once a minute.
        wait = (slot - timezone.now()).total_seconds()
        time.sleep(min(max(wait, 60), 3600))


def start_scheduler(*, delay: float = 5) -> threading.Thread:
    """Check the disk at start if it is a week old, then every week.

    `delay` lets the server come up first.
    """
    thread = threading.Thread(
        target=_schedule,
        args=(server_launch(), delay),
        name="disk-check",
        daemon=True,
    )
    thread.start()
    return thread
