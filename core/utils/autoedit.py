"""What the auto-edit pipeline is told about the games, read from the database.

`game_autoedit` never reads the database: it gets each game as a `GameEntry`
-- its cuts, its archive and proxy renditions, its rushes -- and decides on
its own which cut to trust and which file to read. This module is the only
place that turns rows into those entries, so a change to `Game`, `Cut` or
`Video` stops here.

Two consumers: the export of the whole catalog, which training reads
(`manage.py autoedit_export`), and the record of one game, which the render
queue hands to `propose`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from django.conf import settings

from game_autoedit.config import AUDIO_QUALITY, Paths
from game_autoedit.data.catalog import (
    CutEntry,
    FileEntry,
    GameEntry,
    build_catalog,
    predictable_game,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from core.models.cut import Cut
    from core.models.game import Game
    from core.models.video import Video
    from game_autoedit.data.catalog import Catalog, LabeledGame

# The container every rendition the pipeline reads is filed under.
_FORMAT = "mp4"


def autoedit_paths() -> Paths:
    """Return the pipeline's cache, as the application is configured to see it."""
    cache = settings.AUTOEDIT_CACHE
    return Paths(root=Path(cache)) if cache else Paths()


def _cut_entry(cut: Cut) -> CutEntry:
    """Return a cut as filed: its points, None when its file is not on disk.

    An unreadable file holds no points rather than none at all: the cut is
    there, it is just empty, and the catalog says so.
    """
    path = Path(cut.json_file.path)
    if not path.exists():
        return CutEntry(cut_id=cut.pk, cut_type=cut.type_cut, points=None)
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    points = payload.get("points")
    overlays = payload.get("overlays")
    return CutEntry(
        cut_id=cut.pk,
        cut_type=cut.type_cut,
        points=tuple(points) if isinstance(points, list) else (),
        overlays=tuple(overlays) if isinstance(overlays, list) else (),
        reviewed=payload.get("reviewed") is True,
    )


def _renditions(video: Video | None) -> dict[str, FileEntry] | None:
    """Return a video's files by quality, None when there is no video."""
    if video is None:
        return None
    return {
        video_file.quality: FileEntry(
            path=Path(video_file.path) if video_file.path else None,
            fps=video_file.fps,
        )
        for video_file in video.files.all()
        if video_file.format == _FORMAT
    }


def game_entry(game: Game) -> GameEntry:
    """Describe one game as the pipeline expects it."""
    return GameEntry(
        game_id=game.pk,
        name=game.name,
        group=game.tournament.name,
        cuts=tuple(_cut_entry(cut) for cut in game.cuts.all()),
        archive=_renditions(game.archive_video),
        proxy=_renditions(game.video_proxy),
        rushes=tuple(game.rush_files()),
        win_condition=game.win_condition,
        trim_start=game.rush_trim.start,
        trim_end=game.rush_trim.end,
    )


def game_entries() -> Iterator[GameEntry]:
    """Describe every game that carries at least one cut."""
    # `core/models/__init__.py` is empty, so nothing registers the models at
    # app-loading time: they arrive as a side effect of `core/admin.py` being
    # imported by the admin's autodiscovery. Import Cut explicitly rather than
    # trust that chain — without it the `cuts` reverse accessor may not exist
    # yet and prefetch_related fails with "Cannot find 'cuts' on Game object".
    from core.models.cut import Cut  # noqa: F401
    from core.models.game import Game

    queryset = (
        Game.objects.filter(cuts__isnull=False)
        .select_related("tournament", "archive_video", "video_proxy")
        .prefetch_related("cuts", "archive_video__files", "video_proxy__files")
        .distinct()
        .order_by("id")
    )
    for game in queryset:
        yield game_entry(game)


def export_catalog(
    path: Path | None = None, *, quality: str = AUDIO_QUALITY
) -> Catalog:
    """Write the catalog training reads, and return it.

    Args:
        path: where to write it; the pipeline's own place by default.
        quality: which rendition the audio is read from.
    """
    from game_autoedit.data.manifest import save_manifest

    catalog = build_catalog(game_entries(), quality=quality)
    save_manifest(catalog, path or autoedit_paths().manifest)
    return catalog


def proposal_record(game: Game, *, cut_id: int | None = None) -> LabeledGame:
    """Return what `propose` needs to run on one game.

    Raises:
        UnusableGameError: the game has neither an archive nor its full set
            of rushes on disk.
    """
    return predictable_game(game_entry(game), cut_id=cut_id)
