"""Cut points turned into a timeline the model can be trained against.

The application stores frame numbers on the concatenated rushes, which is
exactly the timeline of the archive. Everything here works in seconds: the
conversion happens once, when the catalog is built, with the game's real fps
(`read_points`). What is left is checking the timeline (`check_labels`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

# A cut shorter than this is a leftover, not a point.
MIN_SEGMENT_SECONDS = 1.0

# Which side of the picture scored the point, as the editor writes it.
SIDES: tuple[str, ...] = ("left", "right")

# Two kept segments closer than this were one action split by the editor.
MERGE_GAP_SECONDS = 0.2


@dataclass(frozen=True)
class Segment:
    """One kept stretch of the game, in seconds on the archive timeline."""

    start: float
    end: float
    point: str = "nopoint"

    @property
    def duration(self) -> float:
        """Return the segment length in seconds."""
        return self.end - self.start


#: The overlay types that say something about the match the model learns:
#: a false start, a change of ends, a set over.
EVENT_KINDS: dict[str, str] = {
    "FalseStart": "false_start",
    "SideSwitch": "side_switch",
    "SetEnd": "set_end",
}

#: The one warning that is an event too: a point called back. The editor
#: offers it as a warning type; older cuts spell it in any case.
REPLAY_KIND = "replay"


@dataclass(frozen=True)
class MatchEvent:
    """Something that happened at an instant of the match, in seconds.

    `kind` is one of `EVENT_KINDS`' values, or `REPLAY_KIND`. Other warnings
    are left out: they are commentary for the viewer, not something to
    predict.
    """

    kind: str
    time: float


def read_events(overlays: Iterable[Any], fps: float) -> list[MatchEvent]:
    """Return the match events of a cut's overlays, in seconds, in order."""
    events: list[MatchEvent] = []
    for overlay in overlays:
        if not isinstance(overlay, dict):
            continue
        kind = EVENT_KINDS.get(str(overlay.get("type", "")))
        if is_replay(overlay):
            kind = REPLAY_KIND
        try:
            tc = float(overlay["tc"])
        except (KeyError, TypeError, ValueError):
            continue
        if kind is not None:
            events.append(MatchEvent(kind, tc / fps))
    return sorted(events, key=lambda event: event.time)


def is_replay(overlay: dict[str, Any]) -> bool:
    """Tell whether a warning calls a point back, however it was spelled."""
    return (
        overlay.get("type") == "Warning"
        and str(overlay.get("warning_type", "")).strip().lower() == REPLAY_KIND
    )


@dataclass
class GameLabels:
    """The full label timeline of one game."""

    game_id: int
    segments: list[Segment]
    warnings: list[str]

    @property
    def ins(self) -> list[float]:
        """Return the start boundaries, in seconds."""
        return [segment.start for segment in self.segments]

    @property
    def outs(self) -> list[float]:
        """Return the end boundaries, in seconds."""
        return [segment.end for segment in self.segments]

    @property
    def has_sides(self) -> bool:
        """Tell whether any segment says which side scored."""
        return any(segment.point in SIDES for segment in self.segments)

    @property
    def kept_seconds(self) -> float:
        """Return the total kept duration."""
        return sum(segment.duration for segment in self.segments)

    def gaps(self) -> list[float]:
        """Return the dead time between consecutive kept segments, in seconds."""
        return [
            nxt.start - cur.end
            for cur, nxt in zip(self.segments, self.segments[1:], strict=False)
        ]


def has_points(points: Iterable[Any]) -> bool:
    """Tell whether a cut's point list holds at least one usable point."""
    return any(
        isinstance(point, dict) and "in" in point and "out" in point for point in points
    )


def has_sides(points: Iterable[Any]) -> bool:
    """Tell whether a cut's point list says, for at least one point, who scored.

    The model never writes a side: a proposal comes out with every point at
    ``nopoint``. A side in the list is therefore the mark of a human pass, and
    is what lets a corrected proposal be told from a raw one.
    """
    return any(
        isinstance(point, dict) and point.get("point") in SIDES for point in points
    )


def read_points(points: Iterable[Any], fps: float) -> tuple[list[Segment], list[str]]:
    """Convert a cut's point list from frames to seconds, as it stands.

    Nothing is checked beyond readability: the segments come back in file
    order, possibly overlapping or inverted, for `check_labels` to judge.

    Args:
        points: the ``points`` list of a cut, in frames.
        fps: the archive frame rate those frames refer to.

    Returns:
        The readable segments, and a warning per point that was not.
    """
    segments: list[Segment] = []
    warnings: list[str] = []
    for raw in points:
        try:
            start = float(raw["in"]) / fps
            end = float(raw["out"]) / fps
        except (KeyError, TypeError, ValueError):
            warnings.append(f"unreadable point ignored: {raw!r}")
            continue
        segments.append(Segment(start, end, raw.get("point") or "nopoint"))
    return segments, warnings


def check_labels(
    segments: Sequence[Segment],
    *,
    game_id: int,
    warnings: Sequence[str] = (),
    duration: float | None = None,
) -> GameLabels:
    """Turn raw segments into a checked timeline.

    Args:
        segments: the points of the cut, in seconds, in any order.
        game_id: the game the cut belongs to, for reporting.
        warnings: anomalies already found upstream, kept at the head of the
            list.
        duration: the audio duration in seconds, when known, to catch cuts that
            run past the end of the media.

    Returns:
        The segments, plus every anomaly found while reading them.
    """
    found = list(warnings)
    kept: list[Segment] = []
    for segment in segments:
        if segment.end <= segment.start:
            found.append(
                f"empty or reversed segment ignored: {segment.start:.2f}-{segment.end:.2f}s"
            )
            continue
        kept.append(segment)

    kept.sort(key=lambda segment: segment.start)
    kept = _drop_overlaps(kept, found)
    kept = _merge_close(kept, found)
    kept = _drop_short(kept, found)

    if duration is not None:
        kept = _clip_to_duration(kept, duration, found)

    return GameLabels(game_id=game_id, segments=kept, warnings=found)


def _drop_overlaps(segments: list[Segment], warnings: list[str]) -> list[Segment]:
    """Drop segments that start before the previous one ended."""
    kept: list[Segment] = []
    for segment in segments:
        if kept and segment.start < kept[-1].end:
            warnings.append(f"overlap ignored: {segment.start:.2f}-{segment.end:.2f}s")
            continue
        kept.append(segment)
    return kept


def _merge_close(segments: list[Segment], warnings: list[str]) -> list[Segment]:
    """Merge segments separated by less than `MERGE_GAP_SECONDS`."""
    merged: list[Segment] = []
    for segment in segments:
        if merged and segment.start - merged[-1].end < MERGE_GAP_SECONDS:
            previous = merged.pop()
            warnings.append(
                f"segments merged around {previous.end:.2f}s "
                f"(gap {segment.start - previous.end:.3f}s)"
            )
            # A point is won at its end, so the later half says who scored.
            point = segment.point if segment.point in SIDES else previous.point
            merged.append(Segment(previous.start, segment.end, point))
            continue
        merged.append(segment)
    return merged


def _drop_short(segments: list[Segment], warnings: list[str]) -> list[Segment]:
    """Drop segments too short to be a real point."""
    kept = []
    for segment in segments:
        if segment.duration < MIN_SEGMENT_SECONDS:
            warnings.append(
                f"segment too short ignored: {segment.duration:.2f}s "
                f"at {segment.start:.2f}s"
            )
            continue
        kept.append(segment)
    return kept


def _clip_to_duration(
    segments: list[Segment], duration: float, warnings: list[str]
) -> list[Segment]:
    """Clip or drop segments that run past the end of the audio."""
    kept: list[Segment] = []
    for segment in segments:
        if segment.start >= duration:
            warnings.append(
                f"segment outside the media ignored: {segment.start:.2f}s > {duration:.2f}s"
            )
            continue
        if segment.end > duration:
            warnings.append(
                f"segment cut at the end of the media: {segment.end:.2f}s -> {duration:.2f}s"
            )
            kept.append(Segment(segment.start, duration, segment.point))
            continue
        kept.append(segment)
    return kept
