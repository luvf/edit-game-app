"""Games made from the takes of a card: a take's span becomes files and bounds.

On the validation page a game is a span of a take, in seconds from its
start, chapters end to end. A game keeps only the chapters it touches, a
start in the first and an end in the last (`Game.source_start`/`source_end`):
that is what its proxy and archive are then encoded from.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils.text import slugify
from django.utils.translation import gettext

if TYPE_CHECKING:
    from pathlib import Path

    from core.models.card import CardImport, CardTake
    from core.models.game import Game
    from core.models.tournament import Team

#: A game ending this close to its last chapter's end runs to its end.
END_SLACK = 0.5


class CardGameError(ValueError):
    """A game that cannot be made as asked, with the reason."""


@dataclass(frozen=True)
class Span:
    """A game's part of a take: which chapters, from where, to where."""

    first: int
    last: int
    start: float
    end: float | None


def take_durations(take: CardTake) -> list[float]:
    """Return the length of each chapter of a take.

    As recorded at its arrival; for a file still on its way, as read in its
    index when the card was sent.
    """
    from core.models.disk_check import TournamentFile
    from core.utils.analysis_lane import take_paths
    from core.utils.media_probe import media_info

    paths = take_paths(take)
    known = dict(
        TournamentFile.objects.filter(path__in=[str(p) for p in paths])
        .exclude(duration=None)
        .values_list("path", "duration")
    )
    sent = take.file_durations or []
    for index, path in enumerate(paths):
        if str(path) not in known and index < len(sent) and sent[index]:
            known[str(path)] = float(sent[index])
    missing = [p for p in paths if str(p) not in known]
    for path, info in zip(missing, media_info(missing), strict=True):
        if info is not None:
            known[str(path)] = info.duration
    if any(str(p) not in known for p in paths):
        raise CardGameError(gettext("The duration of a file of the take is unknown."))
    return [float(known[str(p)] or 0) for p in paths]


def span_of(durations: list[float], start: float, end: float) -> Span:
    """Return the chapters a span of a take covers, and its bounds in them."""
    total = sum(durations)
    if not 0 <= start < end <= total + END_SLACK:
        raise CardGameError(
            gettext("Bounds %(start).0f-%(end).0f s outside the take (%(total).0f s).")
            % {"start": start, "end": end, "total": total}
        )
    offsets = [sum(durations[:i]) for i in range(len(durations))]
    first = max(i for i, offset in enumerate(offsets) if offset <= start)
    last = max(i for i, offset in enumerate(offsets) if offset < end)
    local_end = end - offsets[last]
    return Span(
        first=first,
        last=last,
        start=round(start - offsets[first], 3),
        end=None if local_end >= durations[last] - END_SLACK else round(local_end, 3),
    )


@dataclass(frozen=True)
class GameRequest:
    """One game to make from a card, as the validation page sends it."""

    take: int
    start: float
    end: float
    name: str
    #: The take it ends in, when it runs past its first one: the camera was
    #: stopped and started again during the game. None: the same take.
    end_take: int | None = None
    field_number: int = 0
    day_number: int = 0
    game_number: int = 0
    team1: str | int | None = None
    team2: str | int | None = None
    win_condition: str = ""
    time_limit: int | None = None
    proposal: int | None = None


def _team(value: str | int | None) -> Team | None:
    """Return a team named by its pk or its API link."""
    from core.models.tournament import Team

    if value in (None, ""):
        return None
    text = str(value).rstrip("/")
    pk = text.rsplit("/", 1)[-1]
    if not pk.isdigit():
        raise CardGameError(gettext("Unknown team: %(team)s") % {"team": value})
    team = Team.objects.filter(pk=int(pk)).first()
    if team is None:
        raise CardGameError(gettext("Unknown team: %(team)s") % {"team": value})
    return team


def spread_of(
    takes: list[CardTake], start: float, end: float
) -> tuple[list[str], float, float | None]:
    """Return a game's files and its bounds in them, from takes end to end.

    `takes` are the takes it covers, in order: it starts `start` seconds into
    the first and ends `end` seconds into the last. What lies between two
    takes (the camera stopped) is not filmed, so not in the game.
    """
    if len(takes) == 1:
        span = span_of(take_durations(takes[0]), start, end)
        return takes[0].files[span.first : span.last + 1], span.start, span.end
    first_durations = take_durations(takes[0])
    head = span_of(first_durations, start, sum(first_durations))
    tail = span_of(take_durations(takes[-1]), 0, end)
    files = (
        takes[0].files[head.first :]
        + [name for take in takes[1:-1] for name in take.files]
        + takes[-1].files[: tail.last + 1]
    )
    return files, head.start, tail.end


def _covered(
    card_takes: dict[int, CardTake], take: CardTake, request: GameRequest
) -> list[CardTake]:
    """Return the takes a game covers, in order, or raise."""
    end_take = card_takes.get(request.end_take or take.pk)
    if end_take is None:
        raise CardGameError(
            gettext("Take %(take)s is not from this card.") % {"take": request.end_take}
        )
    if end_take.pk == take.pk:
        return [take]
    if end_take.order < take.order:
        raise CardGameError(gettext("A game ends in a take filmed after its start."))
    if end_take.day_number != take.day_number:
        raise CardGameError(gettext("A game does not run from one day to the next."))
    return sorted(
        (t for t in card_takes.values() if take.order <= t.order <= end_take.order),
        key=lambda t: t.order,
    )


def _make_game(card: CardImport, takes: list[CardTake], request: GameRequest) -> Game:
    from core.models.game import Game
    from core.utils.dataset_utils import get_base_json

    files, source_start, source_end = spread_of(takes, request.start, request.end)
    name = request.name.strip() or f"{card.name} {request.start:.0f}"
    slug = slugify(f"{card.tournament.short_name}-{name}")[:50] or "game"
    game = Game(
        name=name,
        files=files,
        tournament=card.tournament,
        slug=slug,
        source_start=source_start,
        source_end=source_end,
        field_number=request.field_number,
        day_number=request.day_number,
        game_number=request.game_number,
        team1=_team(request.team1),
        team2=_team(request.team2),
        win_condition=request.win_condition,
        time_limit=request.time_limit,
    )
    base = json.loads(get_base_json())
    base.update(
        dir=str(card.tournament.media_path), files=files, filename=f"{slug}.json"
    )
    game.json_file.save(
        f"{slug}.json", ContentFile(json.dumps(base, indent=4).encode()), save=False
    )
    game.save()
    return game


def create_games(card: CardImport, requests: list[GameRequest]) -> list[Game]:
    """Make the games of a card, then queue their low proxy.

    All or nothing: a game that cannot be made leaves none made.
    """
    from core.models.card import GameProposal

    takes = {take.pk: take for take in card.takes.all()}
    with transaction.atomic():
        games = []
        for request in requests:
            take = takes.get(request.take)
            if take is None:
                raise CardGameError(
                    gettext("Take %(take)s is not from this card.")
                    % {"take": request.take}
                )
            game = _make_game(card, _covered(takes, take, request), request)
            if request.proposal is not None:
                GameProposal.objects.filter(pk=request.proposal, take=take).update(
                    game=game
                )
            games.append(game)
    for game in games:
        queue_renders(game, card.proxy_preset)
    return games


def rushes_in_place(game: Game) -> bool:
    """Tell whether every rush of a game is recorded in place, none on its way."""
    from core.models.disk_check import TournamentFile
    from core.utils.game_files import pending_rushes, rush_dir

    folder = rush_dir(game.tournament)
    paths = {str(folder / name) for name in game.files or []}
    return (
        bool(paths)
        and TournamentFile.objects.filter(path__in=paths).count() == len(paths)
        and not pending_rushes(game)
    )


def _noted_lrv(game: Game) -> list[str]:
    """Return the light copy its card noted for each rush of a game, or ""."""
    from core.models.card import CardTake

    light: dict[str, str] = {}
    for take in CardTake.objects.filter(card__tournament=game.tournament):
        for name, copy in zip(take.files, take.lrv_files or [], strict=False):
            if copy:
                light[name] = copy
    return [light.get(name, "") for name in game.files or []]


def lrv_paths(game: Game) -> list[Path] | None:
    """Return the light copies of a game's rushes, when all are in place.

    Read from its card's takes (`CardTake.lrv_files`); None when a chapter
    has none, or one is not recorded in the folder yet or still coming.
    """
    from core.models.disk_check import TournamentFile
    from core.utils.game_files import rush_dir
    from core.utils.rush_upload import pending_names

    names = _noted_lrv(game)
    if not names or not all(names):
        return None
    folder = rush_dir(game.tournament)
    paths = [folder / name for name in names]
    recorded = TournamentFile.objects.filter(path__in=[str(p) for p in paths])
    if recorded.count() != len(set(paths)):
        return None
    if set(names) & pending_names(game.tournament):
        return None
    return paths


def queue_renders(game: Game, preset: str = "low") -> bool:
    """Queue a game's proxy, once what it is made from is in place.

    `preset`: its card's choice; empty, no proxy. `low_lrv` is made from the
    light copies as soon as they are all there, before the rushes; a game
    missing one, not on its way, gets `low`, from the rushes. No archive: it is asked for on
    the game's page, when wanted.

    A game validated while its card is still being sent waits: the analysis
    lane queues it when the last file lands (`queue_waiting_renders`).
    """
    if not preset:
        return False
    if preset == "low_lrv":
        if lrv_paths(game) is not None:
            game.enqueue_proxy_render("low_lrv")
            return True
        from core.utils.rush_upload import pending_names

        if set(_noted_lrv(game)) & pending_names(game.tournament):
            return False  # its light copies are on their way
        preset = "low"
    if not rushes_in_place(game):
        return False
    game.enqueue_proxy_render(preset)
    return True


def queue_waiting_renders() -> list[int]:
    """Queue the renders of the card games that waited for their rushes.

    A game never rendered whose rushes are all files of a card's takes is
    one: whether the card put them in a sub-folder or in `rushs/` itself.
    """
    from core.models.card import CardTake
    from core.models.game import Game
    from core.models.render_queue.ffmpeg import (
        RenderQueueItemProxy,
    )

    # Each file of a card, with the proxy its card asks for.
    preset_of: dict[tuple[int, str], str] = {}
    for take in CardTake.objects.select_related("card"):
        for name in take.files:
            preset_of[(take.card.tournament_id, name)] = take.card.proxy_preset
    tournaments = {tournament for tournament, _ in preset_of}
    waiting = [
        game
        for game in Game.objects.filter(tournament_id__in=tournaments)
        .exclude(pk__in=RenderQueueItemProxy.objects.values("game_id"))
        .select_related("tournament")
        if game.files and all((game.tournament_id, f) in preset_of for f in game.files)
    ]
    queued = []
    for game in waiting:
        preset = preset_of[(game.tournament_id, game.files[0])]
        try:
            if queue_renders(game, preset):
                queued.append(game.pk)
        except ValueError:
            continue
    return queued


def parse_requests(data: Any) -> list[GameRequest]:
    """Read the games the page sends, or raise with what is wrong."""
    if not isinstance(data, list) or not data:
        raise CardGameError(gettext("No game to create."))
    requests = []
    for item in data:
        try:
            requests.append(
                GameRequest(
                    take=int(item["take"]),
                    start=float(item["start"]),
                    end=float(item["end"]),
                    name=str(item.get("name") or ""),
                    field_number=int(item.get("field_number") or 0),
                    day_number=int(item.get("day_number") or 0),
                    game_number=int(item.get("game_number") or 0),
                    team1=item.get("team1"),
                    team2=item.get("team2"),
                    win_condition=str(item.get("win_condition") or ""),
                    time_limit=(
                        int(item["time_limit"]) if item.get("time_limit") else None
                    ),
                    proposal=int(item["proposal"]) if item.get("proposal") else None,
                    end_take=int(item["end_take"]) if item.get("end_take") else None,
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CardGameError(
                gettext("Game badly described: %(item)r") % {"item": item}
            ) from exc
    return requests


def file_urls(take: CardTake) -> list[str]:
    """Return where the player reads each chapter of a take."""
    from core.utils.game_files import rush_url

    return [rush_url(take.card.tournament, name) for name in take.files]


def recorded_durations(take: CardTake) -> list[float | None]:
    """Return each chapter's length as recorded, None where it is not.

    A page never looks at the disk.
    """
    from core.models.disk_check import TournamentFile
    from core.utils.analysis_lane import take_paths

    paths = [str(p) for p in take_paths(take)]
    known = dict(
        TournamentFile.objects.filter(path__in=paths).values_list("path", "duration")
    )
    sent = take.file_durations or []
    return [
        known.get(path) or (sent[index] if index < len(sent) else None)
        for index, path in enumerate(paths)
    ]
