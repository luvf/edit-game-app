"""The look of the overlays a YouTube channel gives its videos.

A theme is a small dict kept on the channel: the colours, the shape, where the
bar sits. Anything it does not say is the default look, and anything it says
wrong is ignored rather than breaking a render.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from typing import TYPE_CHECKING, Any

from jugger_video_manipulation.overlay_render import Style

if TYPE_CHECKING:
    from jugger_video_manipulation.overlay_render import Colour

#: The colours a theme may set, by their `Style` field.
COLOUR_KEYS = (
    "ink",
    "panel",
    "edge",
    "set_won",
    "set_lost",
    "rule",
    "warning_bg",
    "warning_ink",
    "card_ground",
    "card_tint",
)
#: The measurements a theme may set, by their `Style` field.
NUMBER_KEYS = (
    "score_size",
    "name_size",
    "logo_size",
    "margin",
    "radius",
    "padding",
    "gap",
    "bar_height",
    "warning_height",
)
ALIGNMENTS = ("centre", "left", "right")
POSITIONS = ("top", "bottom")
HEX_LENGTHS = (6, 8)


@dataclass(frozen=True)
class Theme:
    """How a channel's overlays look and where the scoreboard sits."""

    style: Style
    #: Where the scoreboard goes unless the cut says.
    position: str = "bottom"


def parse_colour(value: Any) -> Colour | None:
    """Read `#rrggbb`, `#rrggbbaa` or `[r, g, b, a]`; None when it is neither."""
    if isinstance(value, str):
        text = value.removeprefix("#")
        if len(text) not in HEX_LENGTHS:
            return None
        try:
            channels = [int(text[i : i + 2], 16) for i in range(0, len(text), 2)]
        except ValueError:
            return None
    elif isinstance(value, list | tuple) and len(value) in (3, 4):
        if not all(isinstance(c, int) and 0 <= c <= 255 for c in value):  # noqa: PLR2004
            return None
        channels = list(value)
    else:
        return None
    if len(channels) == 3:  # noqa: PLR2004
        channels.append(255)
    return (channels[0], channels[1], channels[2], channels[3])


def theme_from(raw: Any) -> Theme:
    """Return the theme a channel's dict describes, the default for a bad one."""
    if not isinstance(raw, dict):
        return Theme(style=Style())
    changes: dict[str, Any] = {}
    for key in COLOUR_KEYS:
        colour = parse_colour(raw.get(key))
        if colour is not None:
            changes[key] = colour
    for key in NUMBER_KEYS:
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            changes[key] = value
    if raw.get("align") in ALIGNMENTS:
        changes["align"] = raw["align"]
    position = raw.get("position")
    return Theme(
        style=replace(Style(), **changes),
        position=position if position in POSITIONS else "bottom",
    )


def theme_keys() -> list[str]:
    """Return every key a theme may carry, for the admin's help text."""
    known = {f.name for f in fields(Style)}
    return [key for key in (*COLOUR_KEYS, *NUMBER_KEYS, "align") if key in known] + [
        "position"
    ]
