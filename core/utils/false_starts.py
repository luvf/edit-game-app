"""Turning the false starts of older cut files into their own item.

A false start used to be edited as two things: a short point, so the render
kept a moment of it, and a Warning labelled "False start" naming it. That
point then counted as a point everywhere — a chapter, a training label for
the model. A cut file now says it in one item, `FalseStart`, which the render
expands itself (see `jugger_video_manipulation.cut_json_parser`).

This finds the old pairs and merges each one into the new item.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: The label the old warnings carry, case aside.
FALSE_START_LABEL = "false start"

#: A point is the false start's when it is shorter than this, in seconds...
MAX_POINT_SECONDS = 5.0
#: ... and starts between this long before the label and this long after it.
WINDOW_BEFORE_SECONDS = 1.0
WINDOW_AFTER_SECONDS = 5.0


@dataclass(frozen=True)
class Conversion:
    """One false start merged: where it is, and what it was made of."""

    tc: int
    point: dict[str, Any]
    warning: dict[str, Any]


@dataclass
class Result:
    """What a file became, and what was left as it was."""

    payload: dict[str, Any]
    converted: list[Conversion] = field(default_factory=list)
    #: Labels with no point to take, or several: left untouched.
    unmatched: list[dict[str, Any]] = field(default_factory=list)
    ambiguous: list[dict[str, Any]] = field(default_factory=list)


def is_false_start_label(overlay: Any) -> bool:
    """Tell whether an overlay is an old "False start" warning."""
    return (
        isinstance(overlay, dict)
        and overlay.get("type") == "Warning"
        and str(overlay.get("warning_type", "")).strip().lower() == FALSE_START_LABEL
    )


def convert(payload: dict[str, Any], fps: float) -> Result:
    """Merge each old false start of a cut file into a `FalseStart` item.

    A label takes the one short point starting near it: shorter than
    `MAX_POINT_SECONDS`, starting from `WINDOW_BEFORE_SECONDS` before the
    label to `WINDOW_AFTER_SECONDS` after it. The point and the label go, and
    a `FalseStart` comes in, at the point's start, with the label's text. A
    label with no such point, or with several, is left as it is.

    Args:
        payload: the cut file, as read.
        fps: the frame rate its frames are counted in.

    Returns:
        The new payload, untouched when nothing matched, and what was done.
    """
    points = list(payload.get("points") or [])
    overlays = list(payload.get("overlays") or [])
    result = Result(payload=payload)
    taken: set[int] = set()

    for overlay in overlays:
        if not is_false_start_label(overlay):
            continue
        tc = int(overlay.get("tc", 0))
        candidates = [
            index
            for index, point in enumerate(points)
            if index not in taken
            and int(point["out"]) - int(point["in"]) < MAX_POINT_SECONDS * fps
            and tc - WINDOW_BEFORE_SECONDS * fps
            <= int(point["in"])
            <= tc + WINDOW_AFTER_SECONDS * fps
        ]
        if not candidates:
            result.unmatched.append(overlay)
        elif len(candidates) > 1:
            result.ambiguous.append(overlay)
        else:
            taken.add(candidates[0])
            point = points[candidates[0]]
            result.converted.append(
                Conversion(tc=int(point["in"]), point=point, warning=overlay)
            )

    if not result.converted:
        return result

    # Each label is replaced where it stands: the rest of the list keeps its
    # order, and nothing else in the file moves.
    replacement = {
        id(conversion.warning): {
            "type": "FalseStart",
            "tc": conversion.tc,
            "text": str(conversion.warning.get("text", "")),
        }
        for conversion in result.converted
    }
    result.payload = {
        **payload,
        "points": [point for index, point in enumerate(points) if index not in taken],
        "overlays": [replacement.get(id(overlay), overlay) for overlay in overlays],
    }
    return result
