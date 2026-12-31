"""Management command to encode games ahead of their first proposal."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.management.base import BaseCommand

from core.utils.autoedit import autoedit_paths, proposal_record

if TYPE_CHECKING:
    from django.core.management.base import CommandParser

    from game_autoedit.config import Paths


def _encoder(paths: Paths, run: str) -> str:
    """Return the caches a run reads, as its `run.json` names them."""
    payload = json.loads((paths.runs / run / "run.json").read_text())
    return str(payload["encoder"])


def _cached(paths: Paths, encoder: str, game_id: int) -> bool:
    """Tell whether every cache the run reads already holds this game."""
    from game_autoedit.data.embeddings import FUSION, EmbeddingStore

    for key in encoder.split(FUSION):
        store = EmbeddingStore.open(paths.embeddings(key))
        if store is None or not store.has(game_id):
            return False
    return True


class Command(BaseCommand):
    """Fill the caches a proposal needs, for the games that lack them.

    A proposal on a game never encoded spends minutes decoding its pictures
    before the model runs. Done the night after a tournament is imported, it
    makes the proposal itself a matter of seconds. Games without a cut come
    first: they are the ones about to be proposed and labelled.
    """

    help = (
        "Encode, for the run in production, the games whose caches are missing: "
        "audio, sound and pictures, as a proposal would."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        """Add the selection flags."""
        parser.add_argument(
            "--tournament",
            action="append",
            dest="tournaments",
            help="Only this tournament, by name (repeatable).",
        )
        parser.add_argument(
            "--run",
            help=f"Run whose caches to fill (default: {settings.AUTOEDIT_RUN}).",
        )
        parser.add_argument("--device", help="Torch device (default: cuda if any).")

    def handle(self, *args: Any, **options: Any) -> None:
        """Encode every selected game that a proposal would have to encode."""
        from django.db.models import Count

        from core.models.game import Game
        from game_autoedit.data.catalog import UnusableGameError
        from game_autoedit.runs import resolve_device
        from game_autoedit.service import _ensure_audio, _ensure_embeddings

        _ = args
        paths = autoedit_paths()
        encoder = _encoder(paths, options["run"] or str(settings.AUTOEDIT_RUN))
        device = resolve_device(options["device"])

        games = Game.objects.select_related("tournament").annotate(
            cut_count=Count("cuts")
        )
        if options["tournaments"]:
            games = games.filter(tournament__name__in=options["tournaments"])
        missing = [
            game
            for game in games.order_by("cut_count", "id")
            if not _cached(paths, encoder, game.pk)
        ]
        self.stdout.write(f"{len(missing)} game(s) to encode for {encoder}")

        failed = 0
        for index, game in enumerate(missing, start=1):
            label = f"[{index}/{len(missing)}] game {game.pk} {game.name} ({game.tournament.name})"
            started = time.monotonic()
            try:
                record = proposal_record(game)
                minutes = _ensure_audio(record, paths) / 60
                _ensure_embeddings(record, paths, encoder, device)
            except (UnusableGameError, OSError, RuntimeError) as error:
                failed += 1
                self.stdout.write(self.style.WARNING(f"{label} : {error}"))
                continue
            took = time.monotonic() - started
            self.stdout.write(
                f"{label}: {minutes:.1f} min in {took:.0f} s", ending="\n"
            )
            self.stdout.flush()

        self.stdout.write(
            self.style.SUCCESS(f"{len(missing) - failed} encoded, {failed} failed")
        )
