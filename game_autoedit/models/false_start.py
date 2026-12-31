"""Finding false starts: a start that stops a second later, and starts again.

A false start looks like the start of a point — the run, the first clash —
then the end judge calls it, the head referee calls it again, and play stops.
Two seconds later the real point starts. The tagger sees two starts that
close and, with `min_gap`, glues the false start, the pause and the real
point into one segment.

So the question is asked at every `in` peak the decoder finds: is this one
a false start? Read off the embeddings, it was hopeless — 33 examples against
thousands of dimensions, an average precision of 0.1. Read off the shape of
the tagger's own curves, it is plain: after a false start `inside` falls
within two seconds, an `out` peak follows at once, and another `in` comes a
few seconds later. A handful of such readings and a linear probe separate
them at an average precision of 0.7.

That also makes it cheap to keep: the probe is a few numbers, stored in the
cut's comment, and a re-decode asks the same question of the stored curves
with numpy alone.

What the referees say adds to it: the Whisper cache, a few seconds after the
peak, on a few axes (`cues.Projection`) fitted on the training peaks. A
proposal stores the game's Whisper on those axes beside its curves, so a
re-decode still reads it with numpy alone.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from game_autoedit.data.labels import Segment

if TYPE_CHECKING:
    from collections.abc import Sequence

    from game_autoedit.models.cues import Projection
    from game_autoedit.models.probe import Scorer

#: The curve a proposal stores the Whisper axes under.
WHISPER_CURVE = "false_start_whisper"

#: What is read around a start, in seconds from it. The `in` score at the
#: start, `inside` over four stretches after it, the strongest `out` just
#: after, the strongest `in` a little later and much later, and `inside`
#: just before.
READINGS: tuple[tuple[str, str, float, float], ...] = (
    ("in", "max", -0.5, 0.5),
    ("inside", "mean", 0.0, 1.5),
    ("inside", "mean", 1.5, 3.5),
    ("inside", "mean", 3.5, 6.0),
    ("inside", "mean", 6.0, 12.0),
    ("out", "max", 0.3, 4.0),
    ("in", "max", 1.5, 6.0),
    ("in", "max", 6.0, 15.0),
    ("inside", "mean", -6.0, -0.5),
)


@dataclass(frozen=True)
class FalseStartSpec:
    """Where the probe asks, and how its answer is used.

    The probe asks at the decoder's `in` peaks: a false start always has one,
    two to five seconds before the moment it is labelled — the run starts,
    then the judges call it. Asking at the labels themselves would read the
    curves at instants the decoder never offers.

    Attributes:
        threshold: the probability above which a peak is a false start. High,
            because a missed false start costs a cut and a wrong one costs a
            point.
        label_window: where, in seconds after a peak, a labelled false start
            makes that peak one.
        offset: how far after its peak a false start is placed: the median
            gap between the two over the training labels, set when fitting.
        restart_search: where, in seconds after the false start, a glued
            segment's real point may start again. Wide: once called, the
            teams walk back and line up anew, half a minute in the median.
        restart_threshold: how high an `in` peak must be to be that restart;
            lower than the decoder's own, since the probe vouches for it.
        short_segment: a segment starting on a false start and shorter than
            this, in seconds, is the false start alone: it goes.
        tolerance: how close a found false start must be to a labelled one
            to count as found, in seconds.
        axes: how many Whisper axes are read after a peak; none for a probe
            on the curves alone.
        whisper_window: where, in seconds after the peak, they are averaged:
            where the judges call it.
        tuned: the threshold was chosen by cross-validation when fitting,
            and no later search overrides it.
        projection: the Whisper axes themselves, kept in the probe's file
            and not in the spec's JSON: a proposal stores the projected
            curve instead.
    """

    threshold: float = 0.9
    label_window: tuple[float, float] = (1.0, 6.0)
    offset: float = 3.4
    restart_search: tuple[float, float] = (2.0, 60.0)
    restart_threshold: float = 0.2
    short_segment: float = 15.0
    tolerance: float = 2.0
    axes: int = 0
    whisper_window: tuple[float, float] = (1.0, 6.0)
    tuned: bool = False
    projection: Projection | None = field(default=None, compare=False)

    def to_json(self) -> dict[str, Any]:
        """Return the spec as plain JSON values, without the projection."""
        payload = asdict(replace(self, projection=None))
        payload.pop("projection")
        return {
            **payload,
            "label_window": list(self.label_window),
            "restart_search": list(self.restart_search),
            "whisper_window": list(self.whisper_window),
        }

    @classmethod
    def from_json(cls, payload: dict[str, Any] | None) -> FalseStartSpec:
        """Return the spec `to_json` wrote, the defaults for what is missing."""
        payload = dict(payload or {})
        for key in ("label_window", "restart_search", "whisper_window"):
            if key in payload:
                payload[key] = tuple(payload[key])
        names = set(cls.__dataclass_fields__) - {"projection"}
        return cls(**{k: v for k, v in payload.items() if k in names})


@dataclass(frozen=True)
class Curves:
    """The tagger's curves, as the readings need them: one per channel.

    `whisper` is the game's Whisper on the probe's axes, ``(steps, axes)``,
    None when the probe reads none or the proposal did not store it.
    """

    times: np.ndarray
    channels: dict[str, np.ndarray]
    whisper: np.ndarray | None = None

    @classmethod
    def of(
        cls,
        probabilities: np.ndarray,
        times: np.ndarray,
        whisper: np.ndarray | None = None,
    ) -> Curves:
        """Return the curves of a prediction, scored with the default decoding.

        The default spec rather than the one in use: the probe was fitted on
        readings taken one way, and a slider must not change what it reads.
        """
        from game_autoedit.datasets.targets import CHANNEL_INDEX
        from game_autoedit.eval.decode import DecodeSpec, boundary_scores

        scores = boundary_scores(probabilities, times, DecodeSpec())
        return cls(
            times=times,
            channels={
                "in": np.asarray(scores["in"]),
                "out": np.asarray(scores["out"]),
                "inside": probabilities[:, CHANNEL_INDEX["inside"]],
            },
            whisper=whisper,
        )

    @property
    def rate(self) -> float:
        """Return steps per second."""
        if len(self.times) < 2:  # noqa: PLR2004
            return 1.0
        return 1.0 / float(self.times[1] - self.times[0])

    def readings(self, start: float, spec: FalseStartSpec | None = None) -> np.ndarray:
        """Return what `READINGS` see around `start`, then the spec's Whisper axes.

        Axes the curves do not carry read as zeros: the probe then answers
        from the curves alone, as an older proposal would.
        """
        rate, values = self.rate, []
        for channel, how, low, high in READINGS:
            curve = self.channels[channel]
            first = int(max((start + low) * rate, 0))
            last = int(max((start + high) * rate, 0)) + 1
            stretch = curve[first:last]
            if not len(stretch):
                values.append(0.0)
            else:
                values.append(float(stretch.max() if how == "max" else stretch.mean()))
        axes = spec.axes if spec is not None else 0
        if axes:
            heard = np.zeros(axes, dtype=np.float32)
            low, high = spec.whisper_window  # type: ignore[union-attr]
            first = int(max((start + low) * rate, 0))
            last = int(max((start + high) * rate, 0)) + 1
            if self.whisper is not None and self.whisper.shape[1] >= axes:
                stretch = self.whisper[first:last, :axes]
                if len(stretch):
                    heard = stretch.mean(axis=0)
            values.extend(float(value) for value in heard)
        return np.array(values, dtype=np.float32)


@dataclass
class Examples:
    """Peaks to learn from: their readings, 1 for a false start, their game.

    `offsets` are, for the positives, how long after the peak the label sits.
    """

    features: np.ndarray
    targets: np.ndarray
    owners: np.ndarray
    offsets: np.ndarray


def training_examples(
    games: Sequence[tuple[Any, Curves, Sequence[float]]], spec: FalseStartSpec
) -> Examples:
    """Collect the decoder's `in` peaks of `games`, each a false start or not.

    A peak is a false start's when a labelled one falls within `label_window`
    after it; every other peak is a negative — real starts, and whatever else
    the decoder would ask about. Only reviewed games are read: there a false
    start is always marked, so a game without one still teaches what the rest
    looks like. The older cuts rebuilt from a video never mark one, and their
    peaks would teach a hundred false starts as real ones.

    Args:
        games: each prepared game, carrying its events, with the run's curves
            over it and the decoder's `in` peaks.
        spec: the window that ties a peak to a label.
    """
    rows: list[np.ndarray] = []
    targets: list[float] = []
    owners: list[int] = []
    offsets: list[float] = []
    for prepared, curves, peaks in games:
        game = prepared.game
        if not game.reviewed:
            continue
        labels = [e.time for e in game.events if e.kind == "false_start"]
        for peak in peaks:
            after = [
                label - peak
                for label in labels
                if spec.label_window[0] <= label - peak <= spec.label_window[1]
            ]
            rows.append(curves.readings(peak, spec))
            targets.append(1.0 if after else 0.0)
            owners.append(game.game_id)
            offsets.append(min(after) if after else float("nan"))
    return Examples(
        features=np.stack(rows)
        if rows
        else np.zeros((0, len(READINGS) + spec.axes), np.float32),
        targets=np.array(targets, dtype=np.float32),
        owners=np.array(owners, dtype=np.int64),
        offsets=np.array(offsets, dtype=np.float64),
    )


def _restart(
    curves: Curves, after: float, before: float, threshold: float
) -> float | None:
    """Return the strongest `in` peak between two instants, None without one."""
    times, score = curves.times, curves.channels["in"]
    window = (times >= after) & (times <= before)
    if not window.any():
        return None
    indices = np.flatnonzero(window)
    best = indices[int(np.argmax(score[indices]))]
    return float(times[best]) if score[best] >= threshold else None


@dataclass
class Split:
    """Segments once the false starts are taken out, and where those were."""

    segments: list[Segment]
    false_starts: list[float]


def split_false_starts(
    segments: Sequence[Segment],
    peaks: Sequence[float],
    curves: Curves,
    scorer: Scorer,
    spec: FalseStartSpec,
) -> Split:
    """Take the false starts out of decoded segments.

    Each `in` peak the probe reads as a false start becomes one, `offset`
    after it. What it does to the segments depends on where it falls:

    - nowhere in a segment, a burst the decoder already threw away: nothing
      to change;
    - at the start of a short segment, the false start alone: the segment
      goes;
    - at the start of a longer one, the false start glued to the point that
      followed: the segment resumes at the next `in` peak, or stays as it is
      when there is none to resume at.

    A peak inside a segment, not at its start, is play: it is not asked.

    Args:
        segments: the decoded segments, in order.
        peaks: the decoder's `in` peaks, in seconds.
        curves: the tagger's curves.
        scorer: the fitted probe.
        spec: thresholds and windows.
    """
    kept = list(segments)
    found: list[float] = []
    for peak in peaks:
        starting = next(
            (i for i, s in enumerate(kept) if abs(s.start - peak) <= 1.0), None
        )
        inside = any(s.start + 1.0 < peak < s.end for s in kept)
        if inside and starting is None:
            continue
        if scorer.probability(curves.readings(peak, spec)) < spec.threshold:
            continue
        time = peak + spec.offset
        if starting is not None:
            segment = kept[starting]
            if segment.end - segment.start < spec.short_segment:
                kept.pop(starting)
            else:
                restart = _restart(
                    curves,
                    time + spec.restart_search[0],
                    min(time + spec.restart_search[1], segment.end - 1.0),
                    spec.restart_threshold,
                )
                if restart is None:
                    continue
                kept[starting] = Segment(restart, segment.end, segment.point)
        found.append(time)
    return Split(segments=kept, false_starts=sorted(found))
