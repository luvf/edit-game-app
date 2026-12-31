"""Finding side switches: the pause in which the teams changed ends.

A switch happens between two points, never during one, so the question is
asked of every pause (`models.pauses`): did the teams change ends here? It
is answered from the pause alone — its length, the players crossing the
centre of the field, what the referees say — never from the score.

The score was a reading once: the teams may switch once the first of them
reaches half the points. But a proposal's sides come from the side
classifier, often wrong, while the probe was fitted on the labelled ones and
learnt to trust them. The rule is the editor's to apply, on the score a
person corrected.

The pauses the probe believes in most become `SideSwitch` items, at most one
per set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np

from game_autoedit.models.pauses import collect, feature_names

if TYPE_CHECKING:
    from collections.abc import Sequence

    from game_autoedit.data.embeddings import EmbeddingStore, FusedStore
    from game_autoedit.data.labels import Segment
    from game_autoedit.models.cues import Projection
    from game_autoedit.models.pauses import Examples


@dataclass(frozen=True)
class SwitchSpec:
    """What the probe reads, and how sure a switch must be.

    Attributes:
        threshold: the probability above which a pause holds a switch.
        margin: how far outside its pause a labelled switch is still taken as
            that pause's, in seconds.
        axes: how many Whisper axes a pause is read on.
        features: the readings the probe was fitted on, to refuse a probe
            from an older version rather than misread it.
        projection: the Whisper axes themselves, kept in the probe's file
            and not in the spec's JSON.
    """

    threshold: float = 0.5
    margin: float = 5.0
    axes: int = 4
    features: tuple[str, ...] = ()
    projection: Projection | None = field(default=None, compare=False)

    def to_json(self) -> dict[str, Any]:
        """Return the spec as plain JSON values, without the projection."""
        return {
            "threshold": self.threshold,
            "margin": self.margin,
            "axes": self.axes,
            "features": list(self.features),
        }

    @classmethod
    def from_json(cls, payload: dict[str, Any] | None) -> SwitchSpec:
        """Return the spec `to_json` wrote, the defaults for what is missing."""
        payload = dict(payload or {})
        if "features" in payload:
            payload["features"] = tuple(payload["features"])
        names = set(cls.__dataclass_fields__) - {"projection"}
        return cls(**{k: v for k, v in payload.items() if k in names})


def match_format(win_condition: str, name: str = "") -> tuple[int, int] | None:
    """Return a match's sets and points from its short condition, `XaY`.

    The game's own field first; its name otherwise, which often carries it
    (`7105 Unicorsairs vs SpVgg 1a8`). None when neither says.
    """
    for text in (win_condition, name):
        found = re.search(r"(?<![\d])(\d+)a(\d+)", text.lower())
        if found:
            return int(found.group(1)), int(found.group(2))
    return None


def labelled_pauses(
    segments: Sequence[Segment], switches: Sequence[float], margin: float
) -> np.ndarray:
    """Return 1 for every pause that holds a labelled switch, 0 otherwise."""
    targets = np.zeros(max(len(segments) - 1, 0), dtype=np.float32)
    for time in switches:
        for gap in range(len(targets)):
            if segments[gap].end - margin <= time <= segments[gap + 1].start + margin:
                targets[gap] = 1.0
                break
    return targets


def knows_switches(game: Any) -> bool:
    """Tell whether a game says where every one of its switches is.

    A reviewed game marks every switch, so its other pauses had none — and a
    reviewed game that marks none had none at all. An older game that marks
    one is read too: a set allows a single switch, so the rest of its pauses
    are known. An older game that marks none may simply not have been
    labelled for it, and teaches nothing sure.
    """
    return bool(game.reviewed) or any(e.kind == "side_switch" for e in game.events)


def training_examples(
    store: EmbeddingStore | FusedStore, games: Sequence[Any], spec: SwitchSpec
) -> Examples:
    """Collect the pauses of the games whose switches are known."""

    def targets_of(game: Any, segments: Sequence[Segment]) -> np.ndarray | None:
        if not knows_switches(game):
            return None
        switches = [e.time for e in game.events if e.kind == "side_switch"]
        return labelled_pauses(segments, switches, spec.margin)

    width = len(feature_names(spec.projection.axes if spec.projection else 0))
    return collect(store, games, spec.projection, targets_of, width)


def choose_switches(
    probabilities: np.ndarray,
    match: tuple[int, int] | None,
    threshold: float,
    excluded: Sequence[int] = (),
) -> list[int]:
    """Return the pauses that become switches: the likeliest, one per set at most.

    `excluded` pauses are taken already, by a replay: a long pause where the
    teams stand and talk is no switch.
    """
    allowed = match[0] if match is not None else 1
    order = [
        int(i)
        for i in np.argsort(-probabilities)
        if probabilities[i] >= threshold and int(i) not in excluded
    ]
    return sorted(order[: max(allowed, 1)])
