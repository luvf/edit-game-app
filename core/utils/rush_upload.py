"""Rushes sent from a browser: received on the local disk, then put in place.

The way of a file:

1. **receiving** -- the browser sends it in chunks of 32 MB. Each one comes
   with its SHA-256 and is only written if it matches. They are appended to
   `<staging>/<tournament>/<name>.part`, on the local disk: fast, so the
   user is done as soon as the last chunk is there.
2. **received** -- the complete file is read by ffprobe (a file it cannot
   read is dropped) and fingerprinted, then handed to a background copy.
3. **transferring** -- the file is copied to the tournament's rush folder,
   mostly on the NAS, its full SHA-256 worked out on the way. The copy is
   checked (size and both ends) before it is renamed into place and
   recorded, fingerprint and metadata included.
4. **done**, or **failed** with the reason, the staged file kept to retry.

The state lives in `RushUpload`: a server restart resumes the copies that
were waiting or under way, instead of losing them.

A rush already in the folder is never replaced. Before sending, the browser
can ask `lookup` whether the tournament, or another one, already holds a
file with the same name or the same fingerprint.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.utils.game_files import FileActionError, rush_dir, safe_rush_name
from core.utils.rush_fingerprint import (
    READ_SIZE,
    describe,
    fingerprint,
    full_sha256,
    matches,
    name_fields,
    probe,
)

if TYPE_CHECKING:
    from core.models.disk_check import RushUpload, TournamentFile
    from core.models.tournament import Tournament

PART_SUFFIX = ".part"
#: How much of the end of a partial upload is fingerprinted, so that a
#: client resumes only onto the file it was sending.
RESUME_TAIL_SIZE = 1024 * 1024
#: A partial upload left untouched this long is dropped by the disk check.
STALE_UPLOAD_SECONDS = 7 * 24 * 3600


class ChunkChecksumError(FileActionError):
    """A chunk that did not arrive as it was sent: its SHA-256 differs."""


class UnreadableUploadError(FileActionError):
    """A complete upload that ffprobe cannot read: it is dropped."""


class UploadOffsetError(FileActionError):
    """A chunk that does not start where the file on the server ends."""

    def __init__(self, received: int) -> None:
        """Keep how much the server holds: the client resumes from there."""
        super().__init__(
            gettext("The server already holds %(bytes)s bytes of this file.")
            % {"bytes": received}
        )
        self.received = received


# --------------------------------------------------------------------------
# Places
# --------------------------------------------------------------------------


def staging_root() -> Path:
    """Return the local folder uploads are received in."""
    return Path(settings.UPLOAD_STAGING_DIR)


def staging_dir(tournament: Tournament) -> Path:
    """Return the local folder a tournament's uploads are received in."""
    return staging_root() / str(tournament.pk)


def _part_path(tournament: Tournament, name: str) -> Path:
    return staging_dir(tournament) / f"{name}{PART_SUFFIX}"


def _pending(tournament: Tournament, name: str) -> RushUpload | None:
    from core.models.disk_check import RushUpload

    return RushUpload.objects.filter(
        tournament=tournament, name=name, status__in=RushUpload.PENDING
    ).first()


def pending_names(tournament: Tournament) -> set[str]:
    """Return the rushes of a tournament still on their way to the folder."""
    from core.models.disk_check import RushUpload

    return set(
        RushUpload.objects.filter(
            tournament=tournament, status__in=RushUpload.PENDING
        ).values_list("name", flat=True)
    )


def adopt_from_disk(tournament: Tournament, name: str) -> TournamentFile | None:
    """Record a rush that is in the folder but unknown to the database.

    The disk is the truth: a rush put there by hand, by a copy the database
    lost track of, or whose record was dropped while the storage did not
    answer, is still there. Without this the browser sends it again, and the
    copy then refuses to replace it. Returns None when no such file exists.
    """
    from core.models.disk_check import TournamentFile

    target = rush_dir(tournament) / safe_rush_name(name)
    try:
        if not target.is_file():
            return None
        size = target.stat().st_size
    except OSError:
        return None
    record, _ = TournamentFile.objects.get_or_create(
        path=str(target),
        defaults={"tournament": tournament, "size": size, "seen_at": timezone.now()},
    )
    if not record.head_sha256:
        # The fingerprint first, on its own: an unreadable index must not
        # stop the file from being recognised by it.
        try:
            found = fingerprint(target)
        except OSError:
            return record
        record.size = found.size
        record.head_sha256 = found.head_sha256
        record.tail_sha256 = found.tail_sha256
        record.fingerprinted_at = timezone.now()
        record.save()
        describe(record)
    return record


def upload_states(tournament: Tournament, names: list[str]) -> dict[str, Any]:
    """Return the latest upload of each of these names not in place yet."""
    from core.models.disk_check import RushUpload

    found: dict[str, Any] = {}
    for upload in RushUpload.objects.filter(
        tournament=tournament, name__in=names
    ).order_by("pk"):
        if upload.status == RushUpload.Status.DONE:
            found.pop(upload.name, None)
        else:
            found[upload.name] = upload
    return found


# --------------------------------------------------------------------------
# Before sending: what the server already has
# --------------------------------------------------------------------------


def _describe_match(record: Any, tournament: Tournament) -> dict[str, Any]:
    return {
        "tournament_pk": record.tournament_id,
        "tournament": record.tournament.name,
        "name": Path(record.path).name,
        "same_tournament": record.tournament_id == tournament.pk,
    }


def lookup(
    tournament: Tournament,
    name: str,
    size: int | None = None,
    head_sha256: str = "",
    tail_sha256: str = "",
) -> dict[str, Any]:
    """Tell what the database knows of a file about to be sent.

    `same_name`: a rush of that name in the tournament, recorded, received
    and on its way, or partly received (`partial`: to resume), and whether
    its fingerprint is the file's (None when one side is unknown).
    `matches`: the recorded rushes with the file's fingerprint, in this
    tournament or another. Reads the database, and checks on the disk
    that a rush of this tournament it offers is still there.
    """
    from core.models.disk_check import RushUpload, TournamentFile

    name = safe_rush_name(name)
    target = str(rush_dir(tournament) / name)
    known = TournamentFile.objects.filter(path=target).first()
    if known is not None and not Path(known.path).exists():
        # Recorded, but gone from the disk since (deleted by hand): the
        # record is forgotten, the file can be sent again.
        known.delete()
        known = None
    if known is None:
        known = adopt_from_disk(tournament, name)
    coming = _pending(tournament, name)
    same_name = None
    if known is not None or coming is not None:
        theirs = (
            (known.size, known.head_sha256, known.tail_sha256)
            if known is not None and known.head_sha256
            else (coming.size, coming.head_sha256, coming.tail_sha256)
            if coming is not None and coming.head_sha256
            else None
        )
        ours = (size, head_sha256, tail_sha256) if head_sha256 else None
        same_name = {
            # "partial": its upload stopped half way, sending it again goes
            # on from there; "uploading": received whole, being copied.
            "status": (
                "recorded"
                if known is not None
                else "partial"
                if coming is not None and coming.status == RushUpload.Status.RECEIVING
                else "uploading"
            ),
            "same_content": None if theirs is None or ours is None else theirs == ours,
        }
    found: list[dict[str, Any]] = []
    if size and head_sha256 and tail_sha256:
        # A copy in this tournament is only offered if it is still on the
        # disk; one elsewhere is only shown (its drive may not answer).
        found = [
            _describe_match(record, tournament)
            for record in matches(size, head_sha256, tail_sha256, exclude_path=target)
            if record.tournament_id != tournament.pk or Path(record.path).exists()
        ]
        found += [
            {
                "tournament_pk": upload.tournament_id,
                "tournament": upload.tournament.name,
                "name": upload.name,
                "same_tournament": upload.tournament_id == tournament.pk,
            }
            for upload in RushUpload.objects.filter(
                status__in=RushUpload.PENDING,
                size=size,
                head_sha256=head_sha256,
                tail_sha256=tail_sha256,
            )
            .exclude(tournament=tournament, name=name)
            .select_related("tournament")
        ]
    return {"name": name, "same_name": same_name, "matches": found}


# --------------------------------------------------------------------------
# Receiving
# --------------------------------------------------------------------------


def _resume_tail(part: Path, received: int) -> tuple[str | None, int]:
    """Fingerprint the last bytes of a partial upload."""
    size = min(received, RESUME_TAIL_SIZE)
    if not size:
        return None, 0
    with part.open("rb") as stream:
        stream.seek(received - size)
        return hashlib.sha256(stream.read(size)).hexdigest(), size


def upload_status(tournament: Tournament, name: str) -> dict[str, Any]:
    """Tell how much of an upload the server holds, and if the rush exists.

    `exists` comes from the database: a rush recorded in the folder, or one
    already received and on its way there. The end of the partial file is
    fingerprinted: the client starts over if it is another file.
    """
    from core.models.disk_check import RushUpload, TournamentFile

    name = safe_rush_name(name)
    part = _part_path(tournament, name)
    received = part.stat().st_size if part.exists() else 0
    tail, tail_size = _resume_tail(part, received)
    coming = _pending(tournament, name)
    exists = (
        TournamentFile.objects.filter(path=str(rush_dir(tournament) / name)).exists()
        or (coming is not None and coming.status != RushUpload.Status.RECEIVING)
        or adopt_from_disk(tournament, name) is not None
    )
    return {
        "name": name,
        "received": received,
        "exists": exists,
        "part_tail_sha256": tail,
        "part_tail_size": tail_size,
    }


def _append_chunk(part: Path, offset: int, total: int, data: bytes) -> int:
    """Append a chunk to a partial upload; return how much it now holds.

    One writer at a time per file, and the position read under the lock:
    two requests carrying the same chunk (a retry while the first still
    runs, two tabs sending one file) would otherwise both pass the check and
    both append it, and the next chunk would be skipped.

    Raises:
        UploadOffsetError: the chunk does not start where the file ends.
        FileActionError: it would go past the announced size.
    """
    with part.open("ab") as out:
        fcntl.flock(out.fileno(), fcntl.LOCK_EX)
        try:
            received = os.fstat(out.fileno()).st_size
            if offset != received:
                raise UploadOffsetError(received)
            if received + len(data) > total:
                out.truncate(0)
                raise FileActionError(
                    gettext("The file received is larger than announced.")
                )
            out.write(data)
            out.flush()
            return received + len(data)
        finally:
            fcntl.flock(out.fileno(), fcntl.LOCK_UN)


def write_chunk(
    tournament: Tournament,
    name: str,
    offset: int,
    total: int,
    data: bytes,
    checksum: str | None = None,
) -> dict[str, Any]:
    """Append a chunk to an upload; the last one hands the file to the copy.

    A chunk must start where the server's copy ends: a client that lost
    track asks `upload_status` and resumes from there. A chunk sent with a
    `checksum` is only written if its SHA-256 matches.
    """
    from core.models.disk_check import RushUpload

    name = safe_rush_name(name)
    if total <= 0 or offset < 0:
        raise FileActionError(gettext("Invalid size or position."))
    if checksum and hashlib.sha256(data).hexdigest() != checksum.lower():
        raise ChunkChecksumError(gettext("The chunk arrived damaged: send it again."))
    status = upload_status(tournament, name)
    if status["exists"]:
        raise FileActionError(
            gettext("%(name)s is already in the rushs folder, or on its way.")
            % {"name": name}
        )
    part = _part_path(tournament, name)
    part.parent.mkdir(parents=True, exist_ok=True)
    received = _append_chunk(part, offset, total, data)
    upload = _pending(tournament, name) or RushUpload.objects.create(
        tournament=tournament,
        name=name,
        size=total,
        staging_path=str(staging_dir(tournament) / name),
    )
    if received < total:
        return {"name": name, "received": received, "done": False}
    # Under the lock, only the request that wrote the last bytes gets here.
    return _received(upload, part)


def _received(upload: RushUpload, part: Path) -> dict[str, Any]:
    """Check a complete upload, then hand it to the background copy."""
    from core.models.disk_check import RushUpload
    from core.tasks import run_async_task

    staged = Path(upload.staging_path)
    part.rename(staged)
    try:
        fields = probe(staged)
    except OSError as exc:
        staged.unlink(missing_ok=True)
        upload.status = RushUpload.Status.FAILED
        upload.error = str(exc)
        upload.save(update_fields=["status", "error", "updated_at"])
        raise UnreadableUploadError(
            gettext(
                "%(name)s arrived whole but unreadable: it was thrown away, "
                "send it again."
            )
            % {"name": upload.name}
        ) from exc
    found = fingerprint(staged)
    upload.head_sha256 = found.head_sha256
    upload.tail_sha256 = found.tail_sha256
    upload.duration = fields["duration"]
    upload.status = RushUpload.Status.RECEIVED
    upload.save()
    transaction.on_commit(lambda: run_async_task(transfer_upload, upload.pk))
    return {
        "name": upload.name,
        "received": upload.size,
        "done": True,
        "duration": upload.duration,
        "upload": upload.pk,
    }


def cancel_upload(tournament: Tournament, name: str) -> None:
    """Drop what the server holds of an upload still being received."""
    from core.models.disk_check import RushUpload

    name = safe_rush_name(name)
    _part_path(tournament, name).unlink(missing_ok=True)
    RushUpload.objects.filter(
        tournament=tournament, name=name, status=RushUpload.Status.RECEIVING
    ).delete()


def drop_stale_uploads(now: float | None = None) -> list[Path]:
    """Delete the partial uploads untouched for a week, and return them.

    An upload given up on (browser closed, file abandoned) leaves its part
    in the staging folder; the disk check scheduler drops it within the hour.
    """
    from core.models.disk_check import RushUpload

    now = time.time() if now is None else now
    dropped = []
    root = staging_root()
    # `<tournament>/<name>.part`, or `<tournament>/<card>/<name>.part`.
    parts = [*root.glob(f"*/*{PART_SUFFIX}"), *root.glob(f"*/*/*{PART_SUFFIX}")]
    for part in parts:
        try:
            if now - part.stat().st_mtime <= STALE_UPLOAD_SECONDS:
                continue
            part.unlink()
        except OSError:
            continue
        dropped.append(part)
        relative = part.relative_to(root)
        if not relative.parts[0].isdigit():
            continue
        RushUpload.objects.filter(
            tournament_id=int(relative.parts[0]),
            name="/".join(relative.parts[1:]).removesuffix(PART_SUFFIX),
            status=RushUpload.Status.RECEIVING,
        ).delete()
    return dropped


# --------------------------------------------------------------------------
# Putting in place
# --------------------------------------------------------------------------


def _copy_hashing(source: Path, target: Path) -> str:
    """Copy a file, returning its SHA-256, worked out on the way."""
    digest = hashlib.sha256()
    with source.open("rb") as src, target.open("wb") as out:
        while block := src.read(READ_SIZE):
            digest.update(block)
            out.write(block)
        out.flush()
        os.fsync(out.fileno())
    return digest.hexdigest()


def _same_device(source: Path, folder: Path) -> bool:
    try:
        return source.stat().st_dev == folder.stat().st_dev
    except OSError:
        return False


def transfer_upload(upload_pk: int) -> None:
    """Copy a received upload into its rush folder, check it, record it."""
    from core.models.disk_check import RushUpload

    with transaction.atomic():
        upload = (
            RushUpload.objects.select_for_update()
            .select_related("tournament")
            .filter(
                pk=upload_pk,
                status__in=[RushUpload.Status.RECEIVED, RushUpload.Status.TRANSFERRING],
            )
            .first()
        )
        if upload is None:
            return
        upload.status = RushUpload.Status.TRANSFERRING
        upload.error = ""
        upload.save(update_fields=["status", "error", "updated_at"])
    try:
        _put_in_place(upload)
    except (OSError, FileActionError) as exc:
        upload.status = RushUpload.Status.FAILED
        upload.error = str(exc)[:1000]
        upload.save(update_fields=["status", "error", "updated_at"])
        return
    upload.status = RushUpload.Status.DONE
    upload.save(update_fields=["status", "full_sha256", "updated_at"])


def _put_in_place(upload: RushUpload) -> None:
    from core.models.disk_check import TournamentFile

    tournament = upload.tournament
    staged = Path(upload.staging_path)
    # The name can hold a card's folder: `card/GX011167.MP4`.
    target = rush_dir(tournament) / upload.name
    folder = target.parent
    if target.exists():
        # The same file already there: the copy was done, or the rush was put
        # in by hand. Nothing to copy; the staged one is a duplicate.
        record = adopt_from_disk(tournament, upload.name)
        if record is not None and (
            record.size,
            record.head_sha256,
            record.tail_sha256,
        ) == (upload.size, upload.head_sha256, upload.tail_sha256):
            upload.full_sha256 = record.full_sha256
            staged.unlink(missing_ok=True)
            return
        raise FileActionError(
            gettext("%(name)s is already in the rushs folder.") % {"name": upload.name}
        )
    folder.mkdir(parents=True, exist_ok=True)
    fields = probe(staged)
    if _same_device(staged, folder):
        upload.full_sha256 = full_sha256(staged)
        staged.rename(target)
    else:
        temporary = folder / f".{target.name}.tmp-{uuid.uuid4().hex}"
        try:
            upload.full_sha256 = _copy_hashing(staged, temporary)
            copied = fingerprint(temporary)
            if (copied.size, copied.head_sha256, copied.tail_sha256) != (
                upload.size,
                upload.head_sha256,
                upload.tail_sha256,
            ):
                raise FileActionError(
                    gettext("The copy on the storage does not match the file received.")
                )
            temporary.rename(target)
        finally:
            temporary.unlink(missing_ok=True)
        staged.unlink()
    now = timezone.now()
    TournamentFile.objects.update_or_create(
        path=str(target),
        defaults={
            "tournament": tournament,
            "size": upload.size,
            "seen_at": now,
            "head_sha256": upload.head_sha256,
            "tail_sha256": upload.tail_sha256,
            "full_sha256": upload.full_sha256,
            "fingerprinted_at": now,
            "probed_at": now,
            "describe_error": "",
            **fields,
            **name_fields(target),
        },
    )


def retry_transfer(tournament: Tournament, name: str) -> RushUpload:
    """Try again to put a failed upload in place, from its staged file."""
    from core.models.disk_check import RushUpload
    from core.tasks import run_async_task

    upload = (
        RushUpload.objects.filter(
            tournament=tournament,
            name=safe_rush_name(name),
            status=RushUpload.Status.FAILED,
        )
        .order_by("-pk")
        .first()
    )
    if upload is None or not Path(upload.staging_path).exists():
        raise FileActionError(
            gettext("Nothing to resume: the file received is no longer there.")
        )
    if _pending(tournament, upload.name) is not None:
        raise FileActionError(gettext("Another upload of this name is in progress."))
    upload.status = RushUpload.Status.RECEIVED
    upload.save(update_fields=["status", "updated_at"])
    transaction.on_commit(lambda: run_async_task(transfer_upload, upload.pk))
    return upload


def resume_transfers() -> list[int]:
    """Put back to work the copies a restart interrupted, and return them."""
    from core.models.disk_check import RushUpload

    pks = list(
        RushUpload.objects.filter(
            status__in=[RushUpload.Status.RECEIVED, RushUpload.Status.TRANSFERRING]
        ).values_list("pk", flat=True)
    )
    for pk in pks:
        transfer_upload(pk)
    return pks
