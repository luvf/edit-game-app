"""Management command to export the catalog the auto-edit pipeline trains on."""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand

from core.utils.autoedit import autoedit_paths, game_entries

if TYPE_CHECKING:
    from django.core.management.base import CommandParser

    from game_autoedit.data.catalog import Catalog


def _catalog(*, rushes: bool) -> Catalog:
    """Return the catalog, the games without an archive read from their rushes.

    An archive is rendered hours after a tournament comes back, and a game
    labelled in the meantime would wait for it. Its rushes are the archive's
    own material, concatenated in the same order, and its caches are built
    from them already: it is read from them, as a proposal would. Only when
    every rush is on disk; otherwise it stays rejected for its archive.
    """
    from game_autoedit.config import RUSH_QUALITY
    from game_autoedit.data.catalog import Catalog, build_catalog

    entries = list(game_entries())
    catalog = build_catalog(entries)
    if not rushes or not catalog.rejected:
        return catalog
    waiting = {
        rejection.game_id
        for rejection in catalog.rejected
        if "archive" in rejection.reason
    }
    fallback = build_catalog(
        [entry for entry in entries if entry.game_id in waiting], quality=RUSH_QUALITY
    )
    found = {game.game_id for game in fallback.games}
    return Catalog(
        games=sorted([*catalog.games, *fallback.games], key=lambda game: game.game_id),
        rejected=[r for r in catalog.rejected if r.game_id not in found],
    )


class Command(BaseCommand):
    """Write every usable game, its labels and its sources, for training.

    `game_autoedit` never reads the database: its commands read this file.
    Run it again after correcting cuts, or the next training run will not see
    the corrections; the `autoedit-*` make targets run it first.
    """

    help = (
        "Export the auto-edit catalog: usable games, their labels in seconds, "
        "their audio and video sources, and the rejected games with the reason."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        """Add the output path, and whether rushes stand in for archives."""
        parser.add_argument(
            "--out",
            help="Where to write it (default: manifest.json in the auto-edit cache).",
        )
        parser.add_argument(
            "--archives-only",
            action="store_true",
            help="Reject a game without an archive on disk, rather than read its rushes.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Export the catalog and report what it holds."""
        _ = args
        path = Path(options["out"]) if options["out"] else autoedit_paths().manifest
        started = time.monotonic()
        from game_autoedit.config import RUSH_QUALITY
        from game_autoedit.data.manifest import save_manifest

        catalog = _catalog(rushes=not options["archives_only"])
        save_manifest(catalog, path)
        from_rushes = sum(game.quality == RUSH_QUALITY for game in catalog.games)
        if from_rushes:
            self.stdout.write(f"{from_rushes} game(s) lue(s) depuis leurs rushs")
        self.stdout.write(
            self.style.SUCCESS(
                f"{len(catalog.games)} usable game(s), "
                f"{len(catalog.rejected)} rejected -> {path} "
                f"({time.monotonic() - started:.1f} s)"
            )
        )
