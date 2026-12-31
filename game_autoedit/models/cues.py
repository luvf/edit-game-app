"""What is heard and seen around an instant: a few numbers for the event probes.

The probes for false starts, side switches and replays learn from a few dozen
examples each, so they cannot read a whole embedding: a Whisper vector is
1280 numbers. Two narrow views stand in for it.

- What is said: the Whisper cache, projected on a few principal axes fitted
  on the moments the probe is asked about. A referee calling "false start",
  "Seitenwechsel" or a discussion before a replay is speech where the rest is
  crowd and drums; a handful of axes carry that difference.
- How the players move: the optical flow cache (`encoders.motion`). At a side
  switch both teams walk across the centre of the field; at a replay they
  stand while the referees talk.

Each cache is read at its own rate, from the part of a fused store it sits in.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Sequence

    from game_autoedit.data.embeddings import EmbeddingStore, FusedStore

#: The encoder names, as `spec_for_key` gives them, of the caches read here.
WHISPER = "whisper"
MOTION = "motion"
#: What the run's own trunk knows at each step: not an encoder, a view of the
#: tagger (`TrunkView`), which has already read the sound, the pictures and
#: the motion around the instant.
TRUNK = "trunk"


def source_store(
    store: EmbeddingStore | FusedStore | None, name: str
) -> EmbeddingStore | None:
    """Return the cache of encoder `name` inside `store`, None when it has none."""
    from game_autoedit.encoders.base import spec_for_key

    if store is None:
        return None
    keys = getattr(store, "keys", None)
    if keys is None:
        single: EmbeddingStore = store  # type: ignore[assignment]
        return single if spec_for_key(single.encoder).name == name else None
    for key, part in zip(keys, store.stores, strict=True):  # type: ignore[union-attr]
        if spec_for_key(key).name == name:
            return part  # type: ignore[no-any-return]
    return None


class TrunkView:
    """The tagger's last features, read like a cache: `rate` and `load`.

    Computed when a game is first asked for and kept (half precision), so the
    probes of a run read each game's trunk once.
    """

    def __init__(
        self,
        model: Any,
        store: EmbeddingStore | FusedStore,
        device: Any,
        receptive_field: int,
    ) -> None:
        """Bind the run's model to the cache whose games it will read."""
        self.model = model
        self.store = store
        self.device = device
        self.receptive_field = receptive_field
        self.rate = float(store.rate)
        self._games: dict[int, np.ndarray] = {}

    def load(self, game_id: int) -> np.ndarray:
        """Return the game's trunk features, ``(steps, channels)``."""
        if game_id not in self._games:
            from game_autoedit.eval.whole_game import trunk_whole_game

            self._games[game_id] = trunk_whole_game(
                self.model,
                self.store,
                game_id,
                self.device,
                receptive_field=self.receptive_field,
            )
        return self._games[game_id]


def cue_source(store: Any, cue: str) -> Any:
    """Return what `cue` reads from `store`: a cache or a trunk view, or None."""
    if cue == TRUNK:
        return getattr(store, "trunk", None)
    return source_store(store, cue)


def window_means(
    embeddings: np.ndarray, rate: float, windows: Sequence[tuple[float, float]]
) -> np.ndarray:
    """Return the mean embedding over each ``(start, end)`` window, in seconds.

    A window shorter than a step reads the step it falls in; one past the end
    reads zeros.
    """
    steps, dim = embeddings.shape
    rows = np.zeros((len(windows), dim), dtype=np.float32)
    for index, (start, end) in enumerate(windows):
        first = min(max(int(start * rate), 0), steps)
        last = min(max(int(np.ceil(end * rate)), first + 1), steps)
        if last > first:
            rows[index] = embeddings[first:last].astype(np.float32).mean(axis=0)
    return rows


@dataclass(frozen=True)
class Projection:
    """A few principal axes of the Whisper cache, fitted on the probe's moments.

    Fitted on the moments a probe is asked about rather than on whole games:
    over a game, the axes that vary most are play against silence, which the
    tagger already reads.
    """

    mean: np.ndarray
    components: np.ndarray
    #: Where the rows come from: `WHISPER` or `TRUNK`.
    cue: str = WHISPER

    @property
    def axes(self) -> int:
        """Return how many axes the projection keeps."""
        return int(self.components.shape[0])

    @classmethod
    def fit(cls, rows: np.ndarray, axes: int, cue: str = WHISPER) -> Projection:
        """Return the `axes` principal axes of `rows`, read from `cue`."""
        rows = np.asarray(rows, dtype=np.float64)
        mean = rows.mean(axis=0)
        _, _, vt = np.linalg.svd(rows - mean, full_matrices=False)
        return cls(
            mean=mean.astype(np.float32),
            components=vt[:axes].astype(np.float32),
            cue=cue,
        )

    def apply(self, rows: np.ndarray) -> np.ndarray:
        """Return `rows` on the axes, ``(len(rows), axes)``."""
        projected: np.ndarray = (
            np.asarray(rows, dtype=np.float32) - self.mean
        ) @ self.components.T
        return projected

    def to_json(self) -> dict[str, Any]:
        """Return the axes as JSON, for the probe's file."""
        return {
            "mean": self.mean.tolist(),
            "components": self.components.tolist(),
            "cue": self.cue,
        }

    @classmethod
    def from_json(cls, payload: dict[str, Any] | None) -> Projection | None:
        """Return the projection `to_json` wrote, None without one."""
        if not payload:
            return None
        return cls(
            mean=np.asarray(payload["mean"], dtype=np.float32),
            components=np.asarray(payload["components"], dtype=np.float32),
            cue=str(payload.get("cue", WHISPER)),
        )


def projected_curve(
    whisper: Any, game_id: int, projection: Projection, times: np.ndarray
) -> np.ndarray:
    """Return the game's cue (Whisper cache or trunk) on the axes, at `times`: ``(len(times), axes)``.

    Projected at the cache's own rate, then each instant takes its nearest
    step: the curves a proposal stores stay small.
    """
    embeddings = np.asarray(whisper.load(game_id))
    projected = projection.apply(embeddings)
    index = np.clip(
        np.rint(np.asarray(times) * whisper.rate - 0.5).astype(np.int64),
        0,
        max(len(projected) - 1, 0),
    )
    if not len(projected):
        return np.zeros((len(times), projection.axes), dtype=np.float32)
    curve: np.ndarray = projected[index].astype(np.float32)
    return curve
