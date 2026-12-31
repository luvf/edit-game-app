"""The catalog on disk: what the pipeline reads instead of the database.

The application writes it (`manage.py autoedit_export`), the pipeline reads
it. It holds the usable games with their labels already in seconds and their
sources already chosen, plus the rejected games and why, so `inspect` can
still report coverage.

The same record format carries a single game to `propose`, and a run's games
into the run directory: a run then says exactly which games and which labels
it was trained on, whatever the cuts became afterwards.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from game_autoedit.data.catalog import Catalog, LabeledGame, Rejection
from game_autoedit.data.labels import MatchEvent, Segment

if TYPE_CHECKING:
    from collections.abc import Iterable

# 2: games carry their match events and win condition.
VERSION = 2

_HOUR = timedelta(hours=1)
_DAY = timedelta(days=1)


class ManifestError(RuntimeError):
    """The manifest is missing or cannot be read, with what to do about it."""


@dataclass(frozen=True)
class Manifest:
    """A catalog, and when the application exported it."""

    catalog: Catalog
    exported_at: datetime

    def age(self, now: datetime | None = None) -> str:
        """Return how old the export is, for a reader deciding to refresh it."""
        elapsed = (now or datetime.now(UTC)) - self.exported_at
        if elapsed < _HOUR:
            return f"{elapsed / timedelta(minutes=1):.0f} min"
        if elapsed < _DAY:
            return f"{elapsed / _HOUR:.0f} h"
        return f"{elapsed / _DAY:.0f} j"


def game_to_json(game: LabeledGame) -> dict[str, Any]:
    """Return one game as plain JSON values."""
    return {
        "game_id": game.game_id,
        "name": game.name,
        "group": game.group,
        "fps": game.fps,
        "quality": game.quality,
        "audio": [str(path) for path in game.audio_sources],
        "video": [str(path) for path in game.video_sources],
        "cut_id": game.cut_id,
        "cut_type": game.cut_type,
        "points": [
            {"in": point.start, "out": point.end, "point": point.point}
            for point in game.points
        ],
        "point_warnings": list(game.point_warnings),
        "events": [{"kind": event.kind, "time": event.time} for event in game.events],
        "win_condition": game.win_condition,
        "reviewed": game.reviewed,
        "trim_start": game.trim_start,
        "trim_end": game.trim_end,
    }


def game_from_json(data: dict[str, Any]) -> LabeledGame:
    """Return the game `game_to_json` wrote."""
    return LabeledGame(
        game_id=int(data["game_id"]),
        name=str(data.get("name", "")),
        group=str(data.get("group", "")),
        audio_sources=tuple(Path(path) for path in data["audio"]),
        fps=float(data["fps"]),
        quality=str(data["quality"]),
        video_sources=tuple(Path(path) for path in data.get("video", ())),
        points=tuple(
            Segment(float(point["in"]), float(point["out"]), str(point["point"]))
            for point in data.get("points", ())
        ),
        point_warnings=tuple(data.get("point_warnings", ())),
        cut_id=int(data.get("cut_id", 0)),
        cut_type=str(data.get("cut_type", "")),
        events=tuple(
            MatchEvent(str(event["kind"]), float(event["time"]))
            for event in data.get("events", ())
        ),
        win_condition=str(data.get("win_condition", "")),
        reviewed=bool(data.get("reviewed", False)),
        trim_start=float(data.get("trim_start") or 0.0),
        trim_end=None if data.get("trim_end") is None else float(data["trim_end"]),
    )


def games_to_json(games: Iterable[LabeledGame]) -> list[dict[str, Any]]:
    """Return several games as plain JSON values."""
    return [game_to_json(game) for game in games]


def save_manifest(
    catalog: Catalog, path: Path, *, exported_at: datetime | None = None
) -> Path:
    """Write the catalog where the pipeline will read it.

    Written to a sibling file first and moved into place, so a reader never
    sees half an export.
    """
    payload = {
        "version": VERSION,
        "exported_at": (exported_at or datetime.now(UTC)).isoformat(),
        "games": games_to_json(catalog.games),
        "rejected": [
            {
                "game_id": rejection.game_id,
                "name": rejection.name,
                "group": rejection.group,
                "reason": rejection.reason,
            }
            for rejection in catalog.rejected
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_suffix(".tmp")
    staging.write_text(json.dumps(payload, ensure_ascii=False))
    staging.replace(path)
    return path


def load_manifest(path: Path) -> Manifest:
    """Read the catalog the application exported.

    Raises:
        ManifestError: the file is missing, unreadable, or of another version.
    """
    try:
        payload = json.loads(path.read_text())
    except FileNotFoundError as error:
        raise ManifestError(
            f"no catalog export in {path}: run "
            f"`make autoedit-export` (or `python manage.py autoedit_export`)."
        ) from error
    except (OSError, json.JSONDecodeError) as error:
        raise ManifestError(f"unreadable catalog export ({path}): {error}") from error

    if payload.get("version") != VERSION:
        raise ManifestError(
            f"catalog export in version {payload.get('version')!r}, "
            f"expected {VERSION}: run `make autoedit-export` again."
        )

    return Manifest(
        catalog=Catalog(
            games=[game_from_json(game) for game in payload["games"]],
            rejected=[
                Rejection(
                    game_id=int(rejection["game_id"]),
                    name=str(rejection["name"]),
                    group=str(rejection["group"]),
                    reason=str(rejection["reason"]),
                )
                for rejection in payload["rejected"]
            ],
        ),
        exported_at=datetime.fromisoformat(payload["exported_at"]),
    )


def save_game(game: LabeledGame, path: Path) -> Path:
    """Write one game, for `propose` to read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(game_to_json(game), ensure_ascii=False, indent=2))
    return path


def load_game(path: Path) -> LabeledGame:
    """Read the game `save_game` wrote."""
    return game_from_json(json.loads(path.read_text()))
