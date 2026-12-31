"""The typeface of the thumbnails' titles and of the scoreboard's figures.

Anton (SIL Open Font License, `OFL.txt`) is the one that ships. Impact, which it
stands in for, belongs to Monotype and may not be handed out: a machine that
has it keeps using it, from `impact.ttf` in the package above, which neither
the public repository nor the images carry.
"""

from pathlib import Path

_IMPACT = Path(__file__).resolve().parents[1] / "impact.ttf"
_ANTON = Path(__file__).resolve().parent / "Anton-Regular.ttf"

DISPLAY_FONT = _IMPACT if _IMPACT.exists() else _ANTON
