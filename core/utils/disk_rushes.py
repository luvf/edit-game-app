"""Rushes put in a tournament's rush folder by hand, made into a card.

Before the cards, rushes were copied on the disk and "Sync videos" made a
game of each take. The same files can now go through the cards' way: their
takes are found in `rushs/` (and one level of sub-folders), shown, and
imported as a card whose files are already in place
(`CardImport.Source.DISK`). The analysis lane then reads them on the
server and proposes the games, validated on the same page as a card's.

A file already in a card is left out: it has its card. A file already used
by a game is kept, and said so.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

if TYPE_CHECKING:
    from pathlib import Path

    from core.models.card import CardImport
    from core.models.tournament import Tournament


class DiskImportError(ValueError):
    """Rushes that cannot be imported as asked, with the reason."""


@dataclass
class FoundFile:
    """A rush of the folder: its name in it, and what it holds."""

    name: str
    size: int
    duration: float | None
    recorded_at: datetime | None
    #: The games already reading it.
    games: list[str] = field(default_factory=list)
    error: str = ""


@dataclass
class FoundTake:
    """The chapters of one take, as a GoPro split it, in order."""

    take: str
    files: list[FoundFile]

    @property
    def duration(self) -> float:
        """Return the take's length, its chapters end to end."""
        return sum(f.duration or 0 for f in self.files)

    @property
    def recorded_at(self) -> datetime | None:
        """Return when the take began, by the camera's clock."""
        dates = [f.recorded_at for f in self.files if f.recorded_at]
        return min(dates) if dates else None

    def as_dict(self) -> dict[str, Any]:
        """Return the take as the page reads it."""
        return {
            "take": self.take,
            "duration": self.duration,
            "size": sum(f.size for f in self.files),
            "recorded_at": self.recorded_at.isoformat() if self.recorded_at else None,
            "files": [
                {
                    "name": f.name,
                    "size": f.size,
                    "duration": f.duration,
                    "games": f.games,
                    "error": f.error,
                }
                for f in self.files
            ],
        }


def _record(tournament: Tournament, path: Path) -> Any:
    """Return the rush's record, read from the file when it lacks its length.

    What is read is kept: the next search finds it in the database.
    """
    from core.models.disk_check import TournamentFile
    from core.utils.rush_fingerprint import name_fields, probe

    record = TournamentFile.objects.filter(path=str(path)).first()
    if record is not None and record.duration is not None:
        return record
    stat = path.stat()
    now = timezone.now()
    fields: dict[str, Any] = {}
    try:
        fields = probe(path)
        fields["probed_at"] = now
        fields["describe_error"] = ""
    except OSError as exc:
        fields["describe_error"] = str(exc)[:300]
    record, _ = TournamentFile.objects.update_or_create(
        path=str(path),
        defaults={
            "tournament": tournament,
            "size": stat.st_size,
            "seen_at": now,
            **fields,
            **name_fields(path),
        },
    )
    return record


def _take_key(name: str) -> tuple[str, str]:
    """Return what groups a file with its take: its folder and its take."""
    from jugger_video_manipulation.rush_names import gopro_name

    path = PurePosixPath(name)
    folder = str(path.parent) if str(path.parent) != "." else ""
    parsed = gopro_name(path.name)
    take = f"{parsed.video:04d}" if parsed else path.stem
    return folder, take


def find_takes(tournament: Tournament) -> list[FoundTake]:
    """Find the takes of the rush folder that no card holds yet.

    Reads the folder's listing, and each file the database does not know
    the length of (ffprobe: a fraction of a second each).
    """
    from core.models.card import CardTake
    from core.models.game import Game
    from core.utils.game_files import rush_dir
    from jugger_video_manipulation.rush_names import list_rushes

    folder = rush_dir(tournament)
    if not folder.is_dir():
        return []
    in_cards = {
        name
        for files in CardTake.objects.filter(card__tournament=tournament).values_list(
            "files", flat=True
        )
        for name in files
    }
    used: dict[str, list[str]] = {}
    for name, files in Game.objects.filter(tournament=tournament).values_list(
        "name", "files"
    ):
        for rush in files or []:
            used.setdefault(rush, []).append(name)
    takes: dict[tuple[str, str], FoundTake] = {}
    for name in list_rushes(folder):
        if name in in_cards:
            continue
        record = _record(tournament, folder / name)
        key = _take_key(name)
        label = f"{key[0]}/{key[1]}" if key[0] else key[1]
        takes.setdefault(key, FoundTake(take=label, files=[])).files.append(
            FoundFile(
                name=name,
                size=record.size,
                duration=record.duration,
                recorded_at=record.recorded_at,
                games=used.get(name, []),
                error=record.describe_error,
            )
        )
    return sorted(
        takes.values(),
        key=lambda t: (t.recorded_at is None, t.recorded_at or datetime.min, t.take),
    )


def lrv_of(name: str) -> str:
    """Return the name a GoPro gives a chapter's light copy, beside it.

    `GX011167.MP4` -> `GL011167.LRV`; another camera's `C0001.MP4` ->
    `C0001.LRV`. The folder is kept.
    """
    from jugger_video_manipulation.rush_names import gopro_name

    path = PurePosixPath(name)
    stem = path.stem
    if gopro_name(path.name) and stem[:2].upper() in {"GX", "GH"}:
        stem = "GL" + stem[2:]
    return str(path.with_name(f"{stem}.LRV"))


def lrv_files(tournament: Tournament, folder: Path, files: list[str]) -> list[str]:
    """Return each chapter's light copy in the rush folder, empty if none.

    Each one found is recorded, as a file of the folder: a `low_lrv` proxy
    is made from it.
    """
    found = []
    for name in files:
        light = lrv_of(name)
        if (folder / light).is_file():
            _record(tournament, folder / light)
            found.append(light)
        else:
            found.append("")
    return found


def import_takes(
    tournament: Tournament,
    takes: list[dict[str, Any]],
    *,
    name: str = "",
    field_number: int = 0,
) -> CardImport:
    """Make a card of rushes already in the folder: its files are in place.

    `takes`: `{"files": [names in rushs/], "day_number", "field_number"}`,
    in order. The analysis lane finds them complete and reads them.
    """
    from core.models.card import CardImport, CardTake
    from core.models.disk_check import TournamentFile
    from core.utils.game_files import FileActionError, rush_dir, safe_rush_name

    if not takes:
        raise DiskImportError(gettext("No take to import."))
    folder = rush_dir(tournament)
    in_cards = {
        rush
        for files in CardTake.objects.filter(card__tournament=tournament).values_list(
            "files", flat=True
        )
        for rush in files
    }
    rows = []
    for item in takes:
        try:
            files = [safe_rush_name(str(f)) for f in item.get("files") or []]
        except FileActionError as exc:
            raise DiskImportError(str(exc)) from exc
        if not files:
            raise DiskImportError(gettext("A take without a file."))
        taken = [f for f in files if f in in_cards]
        if taken:
            raise DiskImportError(
                gettext("Already in a card: %(files)s") % {"files": ", ".join(taken)}
            )
        records = {
            r.path: r
            for r in TournamentFile.objects.filter(
                path__in=[str(folder / f) for f in files]
            )
        }
        missing = [f for f in files if str(folder / f) not in records]
        if missing:
            raise DiskImportError(
                gettext("Not in the folder: %(files)s") % {"files": ", ".join(missing)}
            )
        found = [records[str(folder / f)] for f in files]
        dates = [r.recorded_at for r in found if r.recorded_at]
        rows.append(
            {
                "take": _take_key(files[0])[1],
                "files": files,
                "file_durations": [r.duration or 0 for r in found],
                "lrv_files": lrv_files(tournament, folder, files),
                "duration": sum(r.duration or 0 for r in found),
                "size": sum(r.size for r in found),
                "recorded_at": min(dates) if dates else None,
                "day_number": int(item.get("day_number") or 0),
                "field_number": (
                    int(item["field_number"])
                    if item.get("field_number") is not None
                    else None
                ),
            }
        )
    with transaction.atomic():
        card = CardImport.objects.create(
            tournament=tournament,
            name=name.strip(),
            folder="",
            source=CardImport.Source.DISK,
            field_number=field_number,
            fields_per_take=any(
                r["field_number"] not in (None, field_number) for r in rows
            ),
        )
        for order, row in enumerate(rows):
            CardTake.objects.create(card=card, order=order, **row)
    return card
