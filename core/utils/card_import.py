"""Where a card's files stand: still to send, partly received, on their way, in place."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from core.utils.game_files import rush_dir

if TYPE_CHECKING:
    from core.models.card import CardImport

#: What a file of a card can be, in the order a card goes through, as codes
#: the page translates. "partial": its upload stopped half way (the page was
#: left); sending the file again goes on from there. "copying": received
#: whole, being copied to the storage.
STATES = ("to_send", "partial", "copying", "failed", "in_place")


def card_progress(card: CardImport) -> dict[str, Any]:
    """Return the state of each file of the card, and the totals.

    Read from the database: the files recorded in the rush folder, and the
    uploads not done yet.
    """
    from core.models.disk_check import RushUpload, TournamentFile

    videos = card.file_names()
    # Their light copies (`.LRV`) are sent too: their state is given, they
    # do not count in the totals.
    lights = [
        name for take in card.takes.all() for name in take.lrv_files or [] if name
    ]
    names = [*videos, *lights]
    folder = rush_dir(card.tournament)
    in_place = set(
        TournamentFile.objects.filter(
            path__in=[str(folder / name) for name in names]
        ).values_list("path", flat=True)
    )
    uploads: dict[str, str] = {}
    for name, status in (
        RushUpload.objects.filter(tournament=card.tournament, name__in=names)
        .order_by("pk")
        .values_list("name", "status")
    ):
        uploads[name] = status
    files = {}
    for name in names:
        if str(folder / name) in in_place:
            files[name] = "in_place"
        elif uploads.get(name) == RushUpload.Status.RECEIVING:
            files[name] = "partial"
        elif uploads.get(name) in RushUpload.PENDING:
            files[name] = "copying"
        elif uploads.get(name) == RushUpload.Status.FAILED:
            files[name] = "failed"
        else:
            files[name] = "to_send"
    counts = {state: 0 for state in STATES}
    for name in videos:
        counts[files[name]] += 1
    return {"files": files, "counts": counts, "total": len(videos)}
