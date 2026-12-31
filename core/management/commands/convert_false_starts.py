"""Management command to turn old false starts into their own cut item."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand

from core.models.cut import Cut
from core.utils.false_starts import convert

if TYPE_CHECKING:
    from django.core.management.base import CommandParser

    from core.models.game import Game

#: The rate of the rushes, when no file of the game records its own.
DEFAULT_FPS = 60000 / 1001


def game_fps(game: Game) -> float:
    """Return the rate a game's cut frames are counted in.

    The frames are the concatenated rushes', which the archive and the proxy
    are rendered at; the first one that recorded its rate says it.
    """
    for video in (game.archive_video, game.video_proxy):
        if video is None:
            continue
        for video_file in video.files.all():
            if video_file.fps:
                return float(video_file.fps)
    return DEFAULT_FPS


def timecode(frame: int, fps: float) -> str:
    """Return a frame as minutes and seconds, to find it in the editor."""
    seconds = frame / fps
    return f"{int(seconds // 60):02d}:{seconds % 60:05.2f}"


class Command(BaseCommand):
    """Merge each "False start" warning and its short point into a FalseStart.

    Shows what it would do unless `--apply` is given. A cut file is written
    under a new name, the old one staying on disk.
    """

    help = (
        "Turn the old false starts (a short point and a 'False start' warning) "
        "into the FalseStart cut item. A preview unless --apply is given."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        """Add the apply flag."""
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Write the converted cut files.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Convert, or show what would be converted."""
        _ = args
        apply = options["apply"]
        converted = unmatched = ambiguous = 0

        cuts = Cut.objects.select_related(
            "game", "game__archive_video", "game__video_proxy"
        ).order_by("pk")
        for cut in cuts:
            try:
                payload = cut.get_json()
            except (OSError, ValueError):
                continue
            fps = game_fps(cut.game)
            result = convert(payload, fps)
            unmatched += len(result.unmatched)
            ambiguous += len(result.ambiguous)
            for overlay in result.ambiguous:
                self.stdout.write(
                    f"  ambiguous  cut {cut.pk}  {timecode(int(overlay['tc']), fps)}  "
                    "several short points: left as it is"
                )
            if not result.converted:
                continue

            converted += len(result.converted)
            for conversion in result.converted:
                point = conversion.point
                length = (int(point["out"]) - int(point["in"])) / fps
                text = conversion.warning.get("text") or "—"
                self.stdout.write(
                    f"  cut {cut.pk:4d} [{cut.type_cut}]  {cut.game.name[:40]:40s}  "
                    f"{timecode(conversion.tc, fps)}  point {length:.2f} s  "
                    f"text: {text}"
                )
            if apply:
                cut.set_json(result.payload)

        verb = "converted" if apply else "to convert"
        self.stdout.write(
            self.style.SUCCESS(
                f"{converted} false start(s) {verb}, {unmatched} label(s) without "
                f"a short point nearby left as they were, {ambiguous} ambiguous"
            )
        )
        if not apply and converted:
            self.stdout.write("Run again with --apply to write the files.")
