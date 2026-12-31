"""Finding replays: the pause in which the referees called a point back.

When a situation was unclear — a hit nobody saw, the jugg's possession —
the referees meet on the field and talk it over, and may have the point
played again. The editor marks it with a `Replay` warning, at the end of the
point called back or in the pause after it: either way, that pause's
(`pauses.pause_of`).

The talk is not the replay: the referees can decide the point stands. So it
is a probe over the pause, like the side switch, and it reads the same
things: how long the pause lasts, whether the players stand or walk across,
and what is said. A long pause where nobody crosses is a replay more than a
switch, and the two are told apart by fitting both.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from game_autoedit.data.labels import REPLAY_KIND
from game_autoedit.models.pauses import collect, feature_names, pause_of

if TYPE_CHECKING:
    from collections.abc import Sequence

    from game_autoedit.data.embeddings import EmbeddingStore, FusedStore
    from game_autoedit.data.labels import Segment
    from game_autoedit.models.cues import Projection
    from game_autoedit.models.pauses import Examples

#: The warning type the editor gives a replay.
REPLAY_WARNING = "Replay"


@dataclass(frozen=True)
class ReplaySpec:
    """What the probe reads, and how sure a replay must be.

    Attributes:
        threshold: the probability above which a pause holds a replay.
        axes: how many Whisper axes a pause is read on.
        length: how long the warning shows, in frames, as the editor sets it.
        features: the readings the probe was fitted on.
        projection: the Whisper axes, kept in the probe's file only.
    """

    threshold: float = 0.5
    axes: int = 4
    length: int = 300
    features: tuple[str, ...] = ()
    projection: Projection | None = field(default=None, compare=False)

    def to_json(self) -> dict[str, Any]:
        """Return the spec as plain JSON values, without the projection."""
        return {
            "threshold": self.threshold,
            "axes": self.axes,
            "length": self.length,
            "features": list(self.features),
        }

    @classmethod
    def from_json(cls, payload: dict[str, Any] | None) -> ReplaySpec:
        """Return the spec `to_json` wrote, the defaults for what is missing."""
        payload = dict(payload or {})
        if "features" in payload:
            payload["features"] = tuple(payload["features"])
        names = set(cls.__dataclass_fields__) - {"projection"}
        return cls(**{k: v for k, v in payload.items() if k in names})


def labelled_pauses(
    segments: Sequence[Segment], replays: Sequence[float]
) -> np.ndarray:
    """Return 1 for every pause a labelled replay belongs to, 0 otherwise."""
    targets = np.zeros(max(len(segments) - 1, 0), dtype=np.float32)
    for time in replays:
        pause = pause_of(segments, time)
        if pause is not None:
            targets[pause] = 1.0
    return targets


def training_examples(
    store: EmbeddingStore | FusedStore, games: Sequence[Any], spec: ReplaySpec
) -> Examples:
    """Collect the pauses of the reviewed games, a replay or not.

    Only reviewed games: an older cut rebuilt from a video never marks one,
    and its pauses would teach replays as ordinary ones.
    """

    def targets_of(game: Any, segments: Sequence[Segment]) -> np.ndarray | None:
        if not game.reviewed:
            return None
        replays = [e.time for e in game.events if e.kind == REPLAY_KIND]
        return labelled_pauses(segments, replays)

    width = len(feature_names(spec.projection.axes if spec.projection else 0))
    return collect(store, games, spec.projection, targets_of, width)


def choose_replays(probabilities: np.ndarray, threshold: float) -> list[int]:
    """Return the pauses that hold a replay: every one above the threshold."""
    return [int(i) for i in np.flatnonzero(probabilities >= threshold)]
