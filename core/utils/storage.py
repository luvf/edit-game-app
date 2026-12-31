"""What a game or a tournament keeps on disk, and how much room it takes.

The game lists show which renditions exist and a bar of the gigabytes:
rushes, archive, proxy, renders. The tournament list adds up its games, and
the rest of its folder.

Nothing here looks at the disk, mostly the NAS, where a stat per file took
seconds per page. The archives, proxies and renders are counted from their
recorded state (`VideoFile.on_disk` and `size`): a row created before ffmpeg
wrote anything, or left by a failed render, is not on disk. The rushes and
the rest of each folder come from the files the last disk check found in it
(`TournamentFile`, see `core.utils.disk_check`): a rush copied since then
counts once the next check has seen it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable

    from core.models.game import Game
    from core.models.tournament import Tournament


@dataclass
class GameStorage:
    """One game's files on disk.

    Attributes:
        proxy_qualities: the qualities of the proxy files on disk.
        archive: whether an archive file is on disk.
        original: bytes of the rushes on disk.
        archive_bytes: bytes of the archive, which stands in for the rushes
            once they are gone.
        proxy: bytes of the proxy files.
        render: bytes of the cut renders, every quality.
    """

    proxy_qualities: set[str] = field(default_factory=set)
    archive: bool = False
    original: int = 0
    archive_bytes: int = 0
    proxy: int = 0
    render: int = 0
    #: The files counted above, so that a folder walk can tell the others.
    paths: set[str] = field(default_factory=set)

    def as_json(self) -> dict[str, Any]:
        """Return the storage as the API sends it."""
        return {
            "proxy_qualities": sorted(self.proxy_qualities),
            "archive": self.archive,
            "bytes": {
                "original": self.original,
                "archive": self.archive_bytes,
                "proxy": self.proxy,
                "render": self.render,
            },
        }


def storage_by_game(games: Iterable[Game]) -> dict[int, GameStorage]:
    """Return what each game keeps on disk, as recorded.

    The games need their tournament loaded: it says where the rushes are.
    """
    from django.db.models import Q

    from core.models.disk_check import TournamentFile
    from core.models.video import VideoFile

    games = list(games)
    found = {game.pk: GameStorage() for game in games}
    rushes = [(game.pk, str(rush)) for game in games for rush in game.rush_files()]
    rush_sizes = dict(
        TournamentFile.objects.filter(
            tournament__in={game.tournament_id for game in games},
            path__in={path for _, path in rushes},
        ).values_list("path", "size")
    )
    for pk, path in rushes:
        size = rush_sizes.get(path)
        if size is not None:
            found[pk].original += size
            found[pk].paths.add(path)

    pks = list(found)
    rows = VideoFile.objects.filter(
        Q(video__game__in=pks)
        | Q(video__game_archive__in=pks)
        | Q(video__cut__game__in=pks),
        on_disk=True,
    ).values_list(
        "video__game",
        "video__game_archive",
        "video__cut__game",
        "quality",
        "path",
        "size",
    )
    # The joins can repeat a row; a file is counted once.
    files = {row[4]: row for row in rows if row[4]}.values()
    for proxy_of, archive_of, render_of, quality, path, recorded_size in files:
        for owner in (proxy_of, archive_of, render_of):
            if owner in found:
                found[owner].paths.add(str(Path(path)))
                break
        size = recorded_size or 0
        if proxy_of in found:
            found[proxy_of].proxy += size
            found[proxy_of].proxy_qualities.add(quality)
        elif archive_of in found:
            found[archive_of].archive_bytes += size
            found[archive_of].archive = True
        elif render_of in found:
            found[render_of].render += size
    return found


def storage_by_tournament(
    tournaments: Iterable[Tournament],
) -> dict[int, dict[str, Any]]:
    """Return the room each tournament takes, its games' files then the rest.

    The games' rushes, archives, proxies and renders are added up as the game
    lists count them. `other` is every other file the last disk check found
    in the tournament's folder: what no game claims — a rush no game lists, a
    leftover from a failed render, a photo.
    """
    from core.models.disk_check import TournamentFile
    from core.models.game import Game

    tournaments = list(tournaments)
    games = Game.objects.filter(tournament__in=tournaments).select_related("tournament")
    by_game = storage_by_game(games)
    owner = {game.pk: game.tournament_id for game in games}

    folders: dict[int, dict[str, int]] = {t.pk: {} for t in tournaments}
    for tournament_pk, path, size in TournamentFile.objects.filter(
        tournament__in=tournaments
    ).values_list("tournament", "path", "size"):
        folders[tournament_pk][path] = size

    found = {
        tournament.pk: {"original": 0, "archive": 0, "proxy": 0, "render": 0}
        for tournament in tournaments
    }
    counted: dict[int, set[str]] = {tournament.pk: set() for tournament in tournaments}
    for pk, storage in by_game.items():
        tournament = owner[pk]
        found[tournament]["original"] += storage.original
        found[tournament]["archive"] += storage.archive_bytes
        found[tournament]["proxy"] += storage.proxy
        found[tournament]["render"] += storage.render
        counted[tournament] |= storage.paths
    for pk, files in folders.items():
        found[pk]["other"] = sum(
            size for path, size in files.items() if path not in counted[pk]
        )
    return {pk: {"bytes": sizes} for pk, sizes in found.items()}
