"""The files of a game: list them, upload rushes, change sources, delete.

A game's footage lives in four kinds of files:

- its rushes, the camera files listed in `Game.files`, in `<tournament>/rushs`;
- its archive, the high-quality master encoded from the rushes;
- its proxies, the light videos it is edited on;
- its renders, one video per cut, in several qualities.

The listing reads only the recorded state (`TournamentFile` for the rushes,
`VideoFile.on_disk` and `size` for the others): the files are mostly on the
NAS, and a page must not look at it. The actions that change a file look at
the disk itself before doing anything.

Deleting is guarded so that a match can never lose its footage:

- a rush only goes once an archive of every game using it is on disk;
- an archive only goes while every rush it was made from is on disk, and
  never when another game shares it;
- no file goes while a queued or running job of the game may read or write it.

Each guard gives the reason it refuses, which the page shows as it is.
"""

from __future__ import annotations

import os
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils.translation import gettext

from core.utils.rush_fingerprint import is_rush_path
from jugger_video_manipulation.rush_names import sort_rushes

if TYPE_CHECKING:
    from core.models.game import Game
    from core.models.tournament import Tournament
    from core.models.video import VideoFile

#: Longest file name a rush may have.
MAX_NAME_LENGTH = 200


class FileActionError(Exception):
    """An action on a file that the guards refuse, with the reason why."""


# --------------------------------------------------------------------------
# Names and places
# --------------------------------------------------------------------------


def safe_rush_name(name: str) -> str:
    """Return `name` as a path inside the rush folder, or raise.

    A rush is a file of the folder, or of one sub-folder of it: an SD card
    unloaded whole goes to its own folder, `rushs/<card>/GX011167.MP4`, so
    that two cameras' files of one name never meet. Nothing else is
    accepted: no deeper path, no `..`, no hidden name (the upload folders
    are hidden).
    """
    parts = [part.strip() for part in str(name).replace("\\", "/").split("/")]
    parts = [part for part in parts if part]
    if not 1 <= len(parts) <= 2 or any(  # noqa: PLR2004
        part.startswith(".") or len(part) > MAX_NAME_LENGTH for part in parts
    ):
        raise FileActionError(gettext("File name refused: %(name)r.") % {"name": name})
    return "/".join(parts)


def rush_dir(tournament: Tournament) -> Path:
    """Return the tournament's rush folder."""
    return Path(tournament.media_path) / "rushs"


def rush_url(tournament: Tournament, name: str) -> str:
    """Return where the media server serves a rush of the tournament."""
    return f"{tournament.tournament_media_url}/rushs/{urllib.parse.quote(name)}"


def _pending_statuses() -> list[str]:
    from core.models.render_queue.base import RenderQueueItemBase

    status = RenderQueueItemBase.Status
    return [status.CREATED, status.WAITING, status.RUNNING]


def _games_with_pending_jobs(games: list[int]) -> set[int]:
    """Return the games among `games` with a job that reads their footage.

    A proxy or archive job reads the rushes or the archive and writes its
    own file; a cut render reads them too.
    """
    from core.models.render_queue.ffmpeg import (
        RenderQueueItemArchive,
        RenderQueueItemCut,
        RenderQueueItemProxy,
    )

    pending = _pending_statuses()
    found: set[int] = set()
    for model in (RenderQueueItemProxy, RenderQueueItemArchive):
        found |= set(
            model.objects.filter(game__in=games, status__in=pending).values_list(
                "game", flat=True
            )
        )
    return found | set(
        RenderQueueItemCut.objects.filter(
            cut__game__in=games, status__in=pending
        ).values_list("cut__game", flat=True)
    )


def _cuts_with_pending_render(game: Game) -> set[int]:
    from core.models.render_queue.ffmpeg import RenderQueueItemCut

    return set(
        RenderQueueItemCut.objects.filter(
            cut__game=game, status__in=_pending_statuses()
        ).values_list("cut", flat=True)
    )


def _games_using_rush(game: Game, name: str) -> list[Game]:
    """Return the other games of the tournament that list the rush `name`."""
    from core.models.game import Game as GameModel

    return [
        other
        for other in GameModel.objects.filter(tournament=game.tournament_id).exclude(
            pk=game.pk
        )
        if name in (other.files or [])
    ]


def _archive_recorded(game: Game) -> bool:
    """Tell whether the game's archive is on disk, as last recorded."""
    return game.archive_video is not None and any(
        f.on_disk for f in game.archive_video.files.all()
    )


# --------------------------------------------------------------------------
# Listing
# --------------------------------------------------------------------------


@dataclass
class FileEntry:
    """One file of a game, as the page shows it."""

    kind: str
    #: What the actions name it by: the file name for a rush, the
    #: VideoFile pk for the others.
    id: str
    name: str
    path: str
    size: int | None
    on_disk: bool
    url: str = ""
    quality: str = ""
    cut: str = ""
    #: Why it cannot be deleted now; empty when it can.
    blocked: str = ""
    #: What deleting it would cost, shown in the confirmation.
    warning: str = ""
    #: A rush on its way from an upload: its state, and why it failed.
    upload: str = ""
    upload_error: str = ""
    #: What was read in a rush: its length, and when the take began.
    duration: float | None = None
    recorded_at: str = ""


def _pending_job() -> str:
    """Why nothing of a game with a render in flight can go."""
    return gettext("A render of this game is queued or running: wait until it ends.")


def _video_entry(video_file: VideoFile, kind: str, **extra: Any) -> FileEntry:
    """Return the entry of an archive, proxy or render file."""
    return FileEntry(
        kind=kind,
        id=str(video_file.pk),
        name=Path(video_file.path).name if video_file.path else "",
        path=video_file.path,
        size=video_file.size,
        on_disk=video_file.on_disk,
        url=video_file.url,
        quality=video_file.quality,
        **extra,
    )


def _rush_blocked(game: Game, others: list[Game], *, pending_job: bool) -> str:
    """Return why a rush of `game`, also used by `others`, must stay."""
    if pending_job:
        return _pending_job()
    if not _archive_recorded(game):
        return gettext("No archive on disk: the rush is the only copy.")
    unarchived = [other.name for other in others if not _archive_recorded(other)]
    if unarchived:
        return gettext("Also used by a game without an archive: %(games)s") % {
            "games": ", ".join(unarchived)
        }
    return ""


def _rush_entries(
    game: Game, records: dict[str, Any], *, pending_job: bool
) -> list[FileEntry]:
    """Return the game's rushes, as recorded, with their uploads if coming."""
    from core.utils.rush_upload import upload_states

    rushes = game.rush_files()
    names = [str(name) for name in game.files or []]
    uploads = upload_states(game.tournament, names)
    entries = []
    for name, path in zip(names, rushes, strict=True):
        record = records.get(str(path))
        size = record.size if record is not None else None
        others = _games_using_rush(game, name)
        blocked = _rush_blocked(game, others, pending_job=pending_job)
        upload = uploads.get(name)
        if upload is not None and not blocked:
            blocked = gettext("Upload: %(state)s.") % {
                "state": upload.get_status_display()
            }
        if size is None and not blocked:
            blocked = gettext("Not on disk.")
        warning = gettext("The rush is erased from the disk; the archive replaces it.")
        if others:
            warning += " " + gettext("It is also used by: %(games)s.") % {
                "games": ", ".join(o.name for o in others)
            }
        entries.append(
            FileEntry(
                kind="rush",
                id=name,
                name=name,
                path=str(path),
                size=size if size is not None else (upload.size if upload else None),
                on_disk=size is not None,
                url=rush_url(game.tournament, name) if size is not None else "",
                blocked=blocked,
                warning=warning,
                upload=upload.status if upload is not None else "",
                upload_error=upload.error if upload is not None else "",
                duration=record.duration if record is not None else None,
                recorded_at=record.recorded_at.isoformat()
                if record is not None and record.recorded_at
                else "",
            )
        )
    return entries


def _archive_entries(
    game: Game, *, rushes_recorded: bool, pending_job: bool
) -> list[FileEntry]:
    """Return the game's archive files."""
    if game.archive_video is None:
        return []
    sharing = [g.name for g in game.archive_video.game_archive.exclude(pk=game.pk)]
    if pending_job:
        blocked = _pending_job()
    elif sharing:
        blocked = gettext(
            "Archive shared with: %(games)s; to be settled separately."
        ) % {"games": ", ".join(sharing)}
    elif not rushes_recorded:
        blocked = gettext(
            "Rushes are missing from the disk: the archive is the only copy of "
            "the game."
        )
    else:
        blocked = ""
    return [
        _video_entry(
            video_file,
            "archive",
            blocked=blocked,
            warning=gettext(
                "The archive is erased; it can be encoded again from the rushes."
            ),
        )
        for video_file in game.archive_video.files.order_by("pk")
    ]


def _proxy_entries(game: Game, *, pending_job: bool) -> list[FileEntry]:
    """Return the game's proxy files."""
    if game.video_proxy is None:
        return []
    return [
        _video_entry(
            video_file,
            "proxy",
            blocked=_pending_job() if pending_job else "",
            warning=gettext(
                "The proxy is erased; it can be generated again from the Video menu."
            ),
        )
        for video_file in game.video_proxy.files.order_by("quality")
    ]


def _render_entries(game: Game) -> list[FileEntry]:
    """Return the render files of the game's cuts."""
    from core.models.media import VideoMetadata
    from core.models.video import VideoFile

    published = set(
        VideoMetadata.objects.filter(video__cut__game=game).values_list(
            "video", flat=True
        )
    )
    busy_cuts = _cuts_with_pending_render(game)
    entries = []
    for video_file in (
        VideoFile.objects.filter(video__cut__game=game)
        .select_related("video__cut")
        .order_by("video__cut__name", "quality")
    ):
        cut = video_file.video.cut
        warning = gettext("The render is erased; it can be made again from the cut.")
        if video_file.video_id in published:
            warning += " " + gettext(
                "This render carries the publication (thumbnail, YouTube)."
            )
        busy = cut.pk in busy_cuts
        entries.append(
            _video_entry(
                video_file,
                "render",
                cut=cut.name,
                blocked=gettext("A render of this cut is queued or running.")
                if busy
                else "",
                warning=warning,
            )
        )
    return entries


def list_game_files(game: Game) -> dict[str, Any]:
    """Return a game's files by kind, from the recorded state only."""
    from core.models.disk_check import TournamentFile

    pending_job = bool(_games_with_pending_jobs([game.pk]))
    rushes = [str(path) for path in game.rush_files()]
    records = {
        record.path: record for record in TournamentFile.objects.filter(path__in=rushes)
    }
    rushes_recorded = bool(rushes) and all(path in records for path in rushes)
    return {
        "rushes": [
            asdict(e) for e in _rush_entries(game, records, pending_job=pending_job)
        ],
        "archive": [
            asdict(e)
            for e in _archive_entries(
                game, rushes_recorded=rushes_recorded, pending_job=pending_job
            )
        ],
        "proxy": [asdict(e) for e in _proxy_entries(game, pending_job=pending_job)],
        "renders": [asdict(e) for e in _render_entries(game)],
        "pending_job": pending_job,
    }


def tournament_rushes(tournament: Tournament) -> list[str]:
    """Return the rush names of the tournament's folder, in order.

    The recorded ones, and those an upload is bringing: a game can list a
    rush before its copy to the folder is over.
    """
    from core.models.disk_check import TournamentFile
    from core.utils.rush_upload import pending_names

    folder = f"{rush_dir(tournament)}{os.sep}"
    names = {
        path[len(folder) :]
        for path in TournamentFile.objects.filter(
            tournament=tournament, path__startswith=folder
        ).values_list("path", flat=True)
    } | pending_names(tournament)
    return sort_rushes(name for name in names if _is_rush_name(name))


def _is_rush_name(name: str) -> bool:
    """Tell whether a name of the rush folder is a rush.

    A camera file of the folder or of one sub-folder of it, nothing hidden.
    """
    return len(Path(name).parts) <= 2 and is_rush_path(f"rushs/{name}")  # noqa: PLR2004


def pending_rushes(game: Game) -> list[str]:
    """Return the game's rushes an upload is still bringing to the folder."""
    from core.utils.rush_upload import pending_names

    coming = pending_names(game.tournament)
    return [name for name in game.files or [] if name in coming]


# --------------------------------------------------------------------------
# Deleting
# --------------------------------------------------------------------------


def _find(entries: list[dict[str, Any]], file_id: str) -> dict[str, Any]:
    for found in entries:
        if found["id"] == str(file_id):
            return found
    raise FileActionError(gettext("This file does not belong to this game."))


def delete_rush(game: Game, name: str) -> None:
    """Delete one of the game's rushes from the disk, if the guards allow it.

    The name stays in `Game.files`: the game still says what it was shot
    from, and the archive stands for it.
    """
    from core.models.disk_check import TournamentFile

    listed = _find(list_game_files(game)["rushes"], name)
    if listed["blocked"]:
        raise FileActionError(listed["blocked"])
    # The recorded state said yes; the disk must agree before anything goes.
    users = [game, *_games_using_rush(game, name)]
    for user in users:
        if not user.has_archive_on_disk():
            raise FileActionError(
                gettext("The archive of %(game)s is not on disk right now.")
                % {"game": user.name}
            )
    path = Path(listed["path"])
    path.unlink(missing_ok=True)
    TournamentFile.objects.filter(path=str(path)).delete()


def delete_video_file(game: Game, kind: str, file_id: str) -> None:
    """Delete an archive, proxy or render file of the game, and its row."""
    from core.models.video import VideoFile

    entries = list_game_files(game)
    key = {"archive": "archive", "proxy": "proxy", "render": "renders"}.get(kind)
    if key is None:
        raise FileActionError(
            gettext("Unknown kind of file: %(kind)r.") % {"kind": kind}
        )
    listed = _find(entries[key], file_id)
    if listed["blocked"]:
        raise FileActionError(listed["blocked"])
    if kind == "archive" and not game.has_rushes_on_disk():
        raise FileActionError(
            gettext("Not all the rushes are on disk right now: the archive is kept.")
        )
    video_file = VideoFile.objects.get(pk=int(file_id))
    with transaction.atomic():
        video_file.delete()
        if video_file.path:
            Path(video_file.path).unlink(missing_ok=True)


def _is_uploaded(video_id: int) -> bool:
    """Tell whether the video of this render is on YouTube."""
    from django.db.models import Q

    from core.models.media import YTVideo
    from core.models.render_queue.upload import RenderQueueItemYouTubeUpload as Upload

    return (
        Upload.objects.filter(yt_video__isnull=False)
        .filter(
            Q(video_metadata__video_id=video_id) | Q(cut__rendered_video_id=video_id)
        )
        .exists()
        or YTVideo.objects.filter(linked_video__video_id=video_id).exists()
    )


def _upload_pending(video_id: int) -> bool:
    """Tell whether an upload of this render is queued or running."""
    from django.db.models import Q

    from core.models.render_queue.upload import RenderQueueItemYouTubeUpload as Upload

    return (
        Upload.objects.filter(status__in=_pending_statuses())
        .filter(
            Q(video_metadata__video_id=video_id) | Q(cut__rendered_video_id=video_id)
        )
        .exists()
    )


def clean_youtube_renders(game: Game) -> dict[str, int]:
    """Delete the YouTube masters of the game's cuts that are on YouTube.

    A master is a 4K file, heavy, made for the upload: once its video is on
    YouTube it only takes room, and it can be rendered again from the cut. One
    that is not uploaded yet, or waits for an upload or a render, is kept.

    Returns:
        How many were `deleted`, how many bytes that `freed`, and how many
        were `kept`.
    """
    from core.models.video import VideoFile

    deleted = freed = kept = 0
    entries = list_game_files(game)["renders"]
    for entry in entries:
        if entry["quality"] != "youtube":
            continue
        video_id = VideoFile.objects.values_list("video_id", flat=True).get(
            pk=int(entry["id"])
        )
        if entry["blocked"] or _upload_pending(video_id) or not _is_uploaded(video_id):
            kept += 1
            continue
        delete_video_file(game, "render", entry["id"])
        deleted += 1
        freed += entry["size"] or 0
    return {"deleted": deleted, "freed": freed, "kept": kept}


# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------


def set_sources(game: Game, files: list[str]) -> list[str]:
    """Set the game's rushes, in the order given, and return them.

    A name must be a rush of the tournament's folder, as recorded, or one
    the game already lists (a rush deleted since stays listable).
    """
    names = list(dict.fromkeys(safe_rush_name(name) for name in files))
    if not names:
        raise FileActionError(gettext("A game has at least one source file."))
    known = set(tournament_rushes(game.tournament)) | set(game.files or [])
    unknown = [name for name in names if name not in known]
    if unknown:
        raise FileActionError(
            gettext("Not in the rushs folder of the tournament: %(files)s.")
            % {"files": ", ".join(unknown)}
        )
    game.files = names
    game.save(update_fields=["files"])
    return names
