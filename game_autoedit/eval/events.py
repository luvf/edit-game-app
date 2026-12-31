"""The match events of a proposal: false starts, side switches and replays.

Pure functions over what the decoder and the probes produced, so the first
proposal and every re-decode after it place the events the same way.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    import numpy as np

    from game_autoedit.data.labels import Segment
    from game_autoedit.eval.decode import Decoded
    from game_autoedit.models.false_start import FalseStartSpec
    from game_autoedit.models.probe import Scorer


def apply_false_starts(
    decoded: Decoded,
    probabilities: np.ndarray,
    times: np.ndarray,
    scorer: Scorer,
    spec: FalseStartSpec,
    whisper: np.ndarray | None = None,
) -> list[float]:
    """Take the false starts out of `decoded`, in place; return where they were.

    Asked at every `in` peak the decoder found: a false start always has one,
    whether the decoder kept it as a start, glued it to the next point, or
    threw it away. `whisper` is the game's Whisper on the probe's axes, at
    `times`, when the probe reads it.
    """
    from game_autoedit.models.false_start import Curves, split_false_starts

    peaks = [peak.time for peak in decoded.peaks if peak.channel == "in"]
    split = split_false_starts(
        decoded.segments, peaks, Curves.of(probabilities, times, whisper), scorer, spec
    )
    decoded.segments = split.segments
    return split.false_starts


def switch_times(segments: Sequence[Segment], pauses: Sequence[int]) -> list[float]:
    """Return the middle of each chosen pause, in seconds."""
    return [(segments[gap].end + segments[gap + 1].start) / 2 for gap in pauses]


def carried_switches(
    overlays: Sequence[Any], segments: Sequence[Segment], fps: float
) -> list[float]:
    """Return the switches of an earlier proposal that still fall in a pause.

    A re-decode moves the boundaries, not the match: a switch stays, moved to
    the middle of the pause that now holds it, unless a point now covers it.
    """
    return _carried(
        overlays, segments, fps, lambda item: item.get("type") == "SideSwitch"
    )


def carried_replays(
    overlays: Sequence[Any], segments: Sequence[Segment], fps: float
) -> list[float]:
    """Return the replays of an earlier proposal that still fall in a pause."""
    from game_autoedit.data.labels import is_replay

    return _carried(overlays, segments, fps, is_replay)


def _carried(
    overlays: Sequence[Any],
    segments: Sequence[Segment],
    fps: float,
    wanted: Callable[[dict[str, Any]], bool],
) -> list[float]:
    """Return the `wanted` items still in a pause, moved to its middle."""
    kept: list[float] = []
    for overlay in overlays:
        if not isinstance(overlay, dict) or not wanted(overlay):
            continue
        try:
            time = float(overlay["tc"]) / fps
        except (KeyError, TypeError, ValueError):
            continue
        for gap in range(len(segments) - 1):
            if segments[gap].end <= time <= segments[gap + 1].start:
                kept.extend(switch_times(segments, [gap]))
                break
    return sorted(set(kept))


def event_overlays(
    false_starts: Sequence[float],
    switches: Sequence[float],
    fps: float,
    replays: Sequence[float] = (),
    replay_length: int = 300,
) -> list[dict[str, Any]]:
    """Return the cut file items for the events, in frames, in order.

    A replay is a `Replay` warning without a text: why the point was called
    back is the editor's to write.
    """
    from game_autoedit.models.replay import REPLAY_WARNING

    items: list[dict[str, Any]] = [
        {"type": "FalseStart", "tc": round(time * fps), "text": ""}
        for time in false_starts
    ]
    items += [{"type": "SideSwitch", "tc": round(time * fps)} for time in switches]
    items += [
        {
            "type": "Warning",
            "warning_type": REPLAY_WARNING,
            "text": "",
            "tc": round(time * fps),
            "length": replay_length,
        }
        for time in replays
    ]
    return sorted(items, key=lambda item: int(item["tc"]))
