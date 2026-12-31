"""The pauses between points, and what can be read off each.

A side switch and a replay both happen between two points, never during one:
the question is asked of every pause. What tells them apart from an ordinary
reset, and from each other, is read off the pause alone — never off the
score. The side classifier's sides are often wrong in a proposal, and a probe
fitted on the labelled ones learnt to trust them.

- How long it lasts: walking to the other end takes longer than resetting,
  and a discussion longer still.
- How the players move (`MOTION_READINGS`): at a switch both teams cross the
  centre of the field; around a replay they stand while the referees talk.
- What the tagger knows there: its trunk on a few axes (`cues.Projection`),
  or an older run's Whisper cache.
- Where it falls in the game: a one-set match switches once a team reaches
  half the points, so about half way through its points. The share of points
  played is no score: it needs no side, only the points themselves.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import numpy as np

from game_autoedit.models.cues import (
    MOTION,
    WHISPER,
    Projection,
    cue_source,
    source_store,
    window_means,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from game_autoedit.data.embeddings import EmbeddingStore, FusedStore
    from game_autoedit.data.labels import Segment

#: The flow readings averaged over a pause, by their name in the motion cache.
MOTION_READINGS: tuple[str, ...] = (
    "centre_speed",
    "centre_moving",
    "left_speed",
    "right_speed",
    "camera_speed",
)

#: A pause needs a point on each side.
MIN_POINTS = 2


def feature_names(axes: int, cue: str = WHISPER) -> tuple[str, ...]:
    """Return the readings of a pause, in order, for `axes` axes of `cue`."""
    return (
        "log_gap",
        "gap_ratio",
        "game_fraction",
        "half_distance",
        "centre_crossing",
        "log_centre_travel",
        *MOTION_READINGS,
        *(f"{cue}_{axis}" for axis in range(axes)),
    )


def pause_windows(segments: Sequence[Segment]) -> list[tuple[float, float]]:
    """Return every pause between consecutive segments, in seconds."""
    return [(a.end, max(b.start, a.end)) for a, b in pairwise(segments)]


def cue_rows(
    store: EmbeddingStore | FusedStore,
    game_id: int,
    segments: Sequence[Segment],
    cue: str = WHISPER,
) -> np.ndarray | None:
    """Return the mean vector of `cue` over every pause, None without it.

    `cue` is the Whisper cache or the run's trunk (`cues.TrunkView`).
    """
    source = cue_source(store, cue)
    if source is None or len(segments) < MIN_POINTS:
        return None
    return window_means(
        np.asarray(source.load(game_id)), source.rate, pause_windows(segments)
    )


def _motion_rows(
    store: EmbeddingStore | FusedStore, game_id: int, windows: list[tuple[float, float]]
) -> np.ndarray:
    """Return the motion readings of every pause; zeros without the cache.

    The horizontal motion of the centre band is read as its magnitude: the
    two teams cross in opposite directions, and the signs cancel out.
    """
    from game_autoedit.encoders.motion import FEATURES

    rows = np.zeros((len(windows), 2 + len(MOTION_READINGS)), dtype=np.float32)
    motion = source_store(store, MOTION)
    if motion is None:
        return rows
    flow = np.asarray(motion.load(game_id), dtype=np.float32)
    crossing = np.abs(flow[:, FEATURES.index("centre_dx")])
    columns = [FEATURES.index(name) for name in MOTION_READINGS]
    for index, (start, end) in enumerate(windows):
        first = min(max(int(start * motion.rate), 0), len(flow))
        last = min(max(int(np.ceil(end * motion.rate)), first + 1), len(flow))
        if last <= first:
            continue
        rows[index, 0] = crossing[first:last].mean()
        rows[index, 1] = np.log1p(crossing[first:last].sum() / motion.rate)
        rows[index, 2:] = flow[first:last][:, columns].mean(axis=0)
    return rows


def pause_features(
    store: EmbeddingStore | FusedStore,
    game_id: int,
    segments: Sequence[Segment],
    projection: Projection | None,
) -> np.ndarray | None:
    """Return the readings of every pause between consecutive segments.

    Args:
        store: the embedding cache; its motion and Whisper parts are read
            when it has them, zeros stand in otherwise.
        game_id: the game.
        segments: the points, in order.
        projection: the Whisper axes; None reads none.

    Returns:
        ``(pauses, len(feature_names(axes)))``, or None without a pause.
    """
    if len(segments) < MIN_POINTS:
        return None
    windows = pause_windows(segments)
    gaps = np.array([end - start for start, end in windows], dtype=np.float32)
    typical = max(float(np.median(gaps)), 1e-6)
    played = np.arange(1, len(windows) + 1, dtype=np.float32) / len(segments)
    parts = [
        np.log1p(gaps)[:, None],
        (gaps / typical)[:, None],
        played[:, None],
        np.abs(played - 0.5)[:, None],
        _motion_rows(store, game_id, windows),
    ]
    if projection is not None:
        rows = cue_rows(store, game_id, segments, projection.cue)
        parts.append(
            projection.apply(rows)
            if rows is not None
            else np.zeros((len(windows), projection.axes), dtype=np.float32)
        )
    return np.concatenate(parts, axis=1).astype(np.float32)


def pause_of(segments: Sequence[Segment], time: float) -> int | None:
    """Return the pause an instant belongs to: the one after the last point started.

    A mark placed in a pause, or at the end of the point before it, is that
    pause's: an editor writes a replay where the point is called back, which
    is often still inside it.
    """
    started = [index for index, segment in enumerate(segments) if segment.start <= time]
    if not started or started[-1] >= len(segments) - 1:
        return None
    return started[-1]


@dataclass
class Examples:
    """Pauses to learn from: their readings, 1 for the event, their game."""

    features: np.ndarray
    targets: np.ndarray
    owners: np.ndarray


def collect(
    store: EmbeddingStore | FusedStore,
    games: Sequence[Any],
    projection: Projection | None,
    targets_of: Callable[[Any, Sequence[Segment]], np.ndarray | None],
    width: int,
) -> Examples:
    """Read the pauses of `games` whose targets `targets_of` knows.

    Args:
        store: the embedding cache.
        games: prepared games, each with its `game` and checked `labels`.
        projection: the Whisper axes.
        targets_of: a game and its segments to a 0/1 target per pause, None
            when the game says nothing sure about this event.
        width: how many readings a pause has, for an empty result.
    """
    rows: list[np.ndarray] = []
    targets: list[np.ndarray] = []
    owners: list[np.ndarray] = []
    for prepared in games:
        segments = prepared.labels.segments
        wanted = targets_of(prepared.game, segments)
        if wanted is None:
            continue
        features = pause_features(store, prepared.game.game_id, segments, projection)
        if features is None:
            continue
        rows.append(features)
        targets.append(wanted)
        owners.append(np.full(len(features), prepared.game.game_id, dtype=np.int64))
    if not rows:
        return Examples(
            np.zeros((0, width), np.float32),
            np.zeros(0, np.float32),
            np.zeros(0, np.int64),
        )
    return Examples(
        np.concatenate(rows), np.concatenate(targets), np.concatenate(owners)
    )


def fit_projection(
    store: EmbeddingStore | FusedStore,
    games: Sequence[Any],
    axes: int,
    keep: Callable[[Any], bool],
    cue: str = WHISPER,
) -> Projection | None:
    """Fit the axes of `cue` on the pauses of the games `keep` accepts.

    None when asked for no axis, or when the store has no such cue.
    """
    if axes <= 0:
        return None
    rows = [
        found
        for prepared in games
        if keep(prepared.game)
        and (
            found := cue_rows(
                store, prepared.game.game_id, prepared.labels.segments, cue
            )
        )
        is not None
    ]
    if not rows:
        return None
    stacked = np.concatenate(rows)
    return Projection.fit(stacked, axes, cue) if len(stacked) > axes else None
