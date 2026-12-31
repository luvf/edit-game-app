"""Order camera files as they were shot, from their names alone.

A GoPro splits a long take into chapters of about 4 GB and numbers them:

- HERO6 and later: `GXccnnnn.MP4` (HEVC) or `GHccnnnn.MP4` (H.264), `cc`
  the chapter (`01`, `02`...; letters, `AA`, `AB`..., in looping mode),
  `nnnn` the video. `GX011179`, `GX021179`, `GX031179` are one take.
- HERO5 and before: `GOPRnnnn.MP4` for the first chapter, then
  `GP01nnnn.MP4`, `GP02nnnn.MP4`...

Sorted by video then chapter, a rush folder reads in shooting order. Any
other name (a Sony `C0001.MP4`, a file renamed by hand) comes after, in
natural order: `C2` before `C10`.

Reading names only, the order costs no look at the files themselves: on a
network drive, a stat per file is what makes a listing slow.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import PurePath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

# A card's files can be renamed `<card>_<name>`: the GoPro name ends it.
_MODERN = re.compile(
    r"^(?:.+_)?G[HX](?P<chapter>[0-9A-Z]{2})(?P<video>\d{4})\.MP4$", re.I
)
_FIRST_CHAPTER = re.compile(r"^(?:.+_)?GOPR(?P<video>\d{4})\.MP4$", re.I)
_LATER_CHAPTER = re.compile(
    r"^(?:.+_)?GP(?P<chapter>\d{2})(?P<video>\d{4})\.MP4$", re.I
)


@dataclass(frozen=True)
class GoProName:
    """What a GoPro file name says: which take, which chapter of it."""

    video: int
    #: `00` for a HERO5's first chapter, then `01`, `02`... or `AA`, `AB`...:
    #: sorted as text, which keeps both in order.
    chapter: str


def gopro_name(name: str) -> GoProName | None:
    """Read a GoPro file name, None when it is not one."""
    if match := _MODERN.match(name):
        return GoProName(int(match["video"]), match["chapter"].upper())
    if match := _FIRST_CHAPTER.match(name):
        return GoProName(int(match["video"]), "00")
    if match := _LATER_CHAPTER.match(name):
        return GoProName(int(match["video"]), match["chapter"])
    return None


def _natural(name: str) -> tuple[tuple[int, int | str], ...]:
    """Split a name into text and numbers, so that `C2` sorts before `C10`."""
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part.lower())
        for part in re.split(r"(\d+)", name)
        if part
    )


def rush_sort_key(name: str) -> tuple[object, ...]:
    """Key ordering camera files as shot: GoPro takes, then the rest.

    A name can carry a folder (`card/GX011167.MP4`, a card unloaded whole):
    the file name orders, the folder keeps two cameras' takes apart. The
    whole name breaks ties: two cameras can number a take the same.
    """
    path = PurePath(name)
    folder = str(path.parent) if str(path.parent) != "." else ""
    parsed = gopro_name(path.name)
    if parsed is not None:
        return (0, folder, parsed.video, parsed.chapter, name.upper())
    return (1, folder, _natural(path.name), name)


def sort_rushes(names: Iterable[str]) -> list[str]:
    """Return the file names in shooting order."""
    return sorted(names, key=rush_sort_key)


def list_rushes(directory: Path, suffixes: Iterable[str] = (".mp4",)) -> list[str]:
    """Return the video file names of a folder, in shooting order.

    The files of its sub-folders too, one level down, as `folder/name`: a
    card unloaded whole has its own. Read from the folder listings alone:
    they say which entries are files, so no file is looked at one by one.
    The suffixes ignore case; hidden entries are skipped.
    """
    wanted = {suffix.lower() for suffix in suffixes}

    def videos(folder: Path, prefix: str) -> list[str]:
        with os.scandir(folder) as entries:
            return [
                f"{prefix}{entry.name}"
                for entry in entries
                if not entry.name.startswith(".")
                and PurePath(entry.name).suffix.lower() in wanted
                and entry.is_file()
            ]

    names = videos(directory, "")
    with os.scandir(directory) as entries:
        folders = [
            entry.name
            for entry in entries
            if entry.is_dir() and not entry.name.startswith(".")
        ]
    for folder in folders:
        names += videos(directory / folder, f"{folder}/")
    return sort_rushes(names)
