"""What the application offers as training material, and what it can be run on.

The application describes each game as it files it -- its cuts, its archive
and proxy renditions, its rushes -- in a `GameEntry`, with no decision taken.
Every decision is taken here: which cut is trusted, which file the audio and
the pictures are read from, which games are usable at all. The application
side (`core.autoedit`) only reads its database; this side never does.

A game is usable when it carries a cut with points *and* an audio source that
is actually on disk. Everything else is reported as a rejection rather than
silently dropped, because the missing archives are being rendered over time and
the coverage is worth watching between runs.

Training reads archives only -- one audio profile, the one the measurements
were made on. Proposing is allowed to fall back to a game's rushes, because a
game filmed yesterday has no archive yet and waiting for one is hours.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from game_autoedit.config import (
    ARCHIVE_QUALITIES,
    AUDIO_QUALITY,
    CUT_TYPE_PRIORITY,
    DEFAULT_FPS,
    PREDICTED_CUT_TYPE,
    RUSH_QUALITY,
)
from game_autoedit.data.labels import (
    check_labels,
    has_points,
    has_sides,
    read_events,
    read_points,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from pathlib import Path

    from game_autoedit.data.labels import GameLabels, MatchEvent, Segment


@dataclass(frozen=True)
class FileEntry:
    """One rendition of a video, as the application files it.

    `path` is None when the row holds no path at all.
    """

    path: Path | None
    fps: float | None = None

    @property
    def on_disk(self) -> bool:
        """Tell whether the file is there, whatever the path holds.

        `Path.exists` only swallows the errors that mean "not there": a path
        too long for the filesystem, or one holding a null byte, raises.
        """
        if self.path is None:
            return False
        try:
            return self.path.exists()
        except (OSError, ValueError):
            return False


@dataclass(frozen=True)
class CutEntry:
    """One cut of a game: its type and its points, in frames.

    `points` is None when the cut file is missing from disk. `reviewed` is
    the box ticked in the editor: someone went over the whole cut.
    """

    cut_id: int
    cut_type: str
    points: tuple[Any, ...] | None
    overlays: tuple[Any, ...] = ()
    reviewed: bool = False


@dataclass(frozen=True)
class GameEntry:
    """What the application knows about a game, before any choice is made.

    `archive` and `proxy` map a quality name to its file; None means no such
    video is attached to the game at all.
    """

    game_id: int
    name: str
    group: str
    cuts: tuple[CutEntry, ...] = ()
    archive: Mapping[str, FileEntry] | None = None
    proxy: Mapping[str, FileEntry] | None = None
    rushes: tuple[Path, ...] = ()
    win_condition: str = ""
    #: The game is only part of its rushes (a day-long take): `trim_start` is
    #: where it begins in the first rush, `trim_end` where it stops in the
    #: last one (None: its end), in seconds. Its archive, encoded over the
    #: game alone, is read whole.
    trim_start: float = 0.0
    trim_end: float | None = None

    @property
    def segmented(self) -> bool:
        """Tell whether the game is only a part of its rushes."""
        return self.trim_start > 0 or self.trim_end is not None


@dataclass(frozen=True)
class LabeledGame:
    """One game the pipeline can read, with its labels when it has some.

    `audio_sources` is a tuple because a game without an archive is read from
    its rushes, which are several files concatenated in order -- exactly the
    order the archive would have been rendered from.

    `events` are the false starts, side switches and set ends the cut marks,
    in seconds; `win_condition` is the game's short code (`1a10`), which says
    when a side switch is due.

    `reviewed` says the whole cut was gone over: its points, sides, false
    starts and side switches. Only then does a missing event mean there was
    none; the older cuts rebuilt from a video carry the points alone.

    `group` is the unit kept together when partitioning (the tournament: one
    venue, one camera, one crowd). `points` are the labels as the cut holds
    them, in seconds and unchecked; `labels` checks them. A game proposed for
    has no points.
    """

    game_id: int
    name: str
    group: str
    audio_sources: tuple[Path, ...]
    fps: float
    quality: str = AUDIO_QUALITY
    video_sources: tuple[Path, ...] = ()
    points: tuple[Segment, ...] = ()
    point_warnings: tuple[str, ...] = ()
    cut_id: int = 0
    cut_type: str = PREDICTED_CUT_TYPE
    events: tuple[MatchEvent, ...] = ()
    win_condition: str = ""
    reviewed: bool = False
    #: Where the game sits in its sources, when they are the rushes of a
    #: longer take: see `GameEntry`. The archive is read whole.
    trim_start: float = 0.0
    trim_end: float | None = None

    @property
    def audio_source(self) -> Path:
        """Return the first audio source, for probing and for logs."""
        return self.audio_sources[0]

    def labels(self, duration: float | None = None) -> GameLabels:
        """Return the checked label timeline, clipped to `duration` if known."""
        return check_labels(
            self.points,
            game_id=self.game_id,
            warnings=self.point_warnings,
            duration=duration,
        )


class UnusableGameError(RuntimeError):
    """A game the model cannot be run on, with the reason a user can act on."""


@dataclass(frozen=True)
class Rejection:
    """A game that carries a cut but cannot be used, and why."""

    game_id: int
    name: str
    group: str
    reason: str


@dataclass(frozen=True)
class Catalog:
    """The usable games and the ones held back."""

    games: list[LabeledGame]
    rejected: list[Rejection]

    def groups(self) -> list[str]:
        """Return the sorted groups covered by the usable games."""
        return sorted({game.group for game in self.games})

    def by_group(self) -> dict[str, list[LabeledGame]]:
        """Group the usable games by their group."""
        grouped: dict[str, list[LabeledGame]] = {}
        for game in self.games:
            grouped.setdefault(game.group, []).append(game)
        return grouped

    def rejection_counts(self) -> dict[str, int]:
        """Count rejections per reason."""
        counts: dict[str, int] = {}
        for rejection in self.rejected:
            counts[rejection.reason] = counts.get(rejection.reason, 0) + 1
        return counts

    def select(
        self,
        *,
        groups: Iterable[str] | None = None,
        game_ids: Iterable[int] | None = None,
        exclude_groups: Iterable[str] | None = None,
    ) -> Catalog:
        """Return the part of the catalog in `groups` and `game_ids`, if given.

        `exclude_groups` leaves those groups out, whatever else is asked.
        """
        wanted_groups = set(groups) if groups is not None else None
        wanted_ids = set(game_ids) if game_ids is not None else None
        left_out = set(exclude_groups or ())

        def keep(game_id: int, group: str) -> bool:
            return (
                group not in left_out
                and (wanted_groups is None or group in wanted_groups)
                and (wanted_ids is None or game_id in wanted_ids)
            )

        return Catalog(
            games=[game for game in self.games if keep(game.game_id, game.group)],
            rejected=[r for r in self.rejected if keep(r.game_id, r.group)],
        )


def pick_cut(cuts: Sequence[CutEntry]) -> CutEntry:
    """Return the most trustworthy cut of a game.

    Games occasionally carry several cuts, mixing a reconstructed one with the
    one that came from the actual edit. `CUT_TYPE_PRIORITY` decides; ties go to
    the most recent row.

    An annotated cut comes first, whatever its type: a point that says which
    side won it has been gone over by hand, since no model writes a side, and
    that is worth more than the type it was filed under. Without this rule,
    five games of a tournament sat in the catalog with their 66 labelled sides
    ignored, read from their reconstructed `VID` twin instead.

    Then the usual order: a real edit, then a cut rebuilt from the video.
    """
    order = {type_cut: rank for rank, type_cut in enumerate(CUT_TYPE_PRIORITY)}

    def rank(cut: CutEntry) -> tuple[int, int, int]:
        return (
            0 if cut.reviewed or has_sides(cut.points or ()) else 1,
            order.get(cut.cut_type, len(order)),
            -cut.cut_id,
        )

    return min(cuts, key=rank)


@dataclass(frozen=True)
class AudioSource:
    """Where a game's audio comes from, or why it cannot be read."""

    paths: tuple[Path, ...]
    fps: float = DEFAULT_FPS
    quality: str = AUDIO_QUALITY
    reason: str | None = None
    trim_start: float = 0.0
    trim_end: float | None = None

    @property
    def path(self) -> Path | None:
        """Return the first file, or None when there is nothing to read."""
        return self.paths[0] if self.paths else None


def is_human_cut(cut: CutEntry) -> bool:
    """Tell whether a cut can be trusted as training material.

    Every cut is, except a proposal nobody has gone over. One that is ticked
    reviewed has been; so has one that says who scored its points, from before
    the box existed: the model never writes a side, so the side is the trace
    of the human pass that also corrected the boundaries.
    """
    if cut.cut_type != PREDICTED_CUT_TYPE:
        return True
    return cut.reviewed or has_sides(cut.points or ())


def _qualities_for(quality: str) -> tuple[str, ...]:
    """Return the quality names to try, in order of preference."""
    return ARCHIVE_QUALITIES if quality == AUDIO_QUALITY else (quality,)


def _rush_source(game: GameEntry, *, allow_trim: bool = False) -> AudioSource:
    """Return the game's rushes, when all of them are on disk.

    A game that is only part of its rushes is read from them only when
    `allow_trim` says the reader cuts it to the game (proposing does; what
    reads the sources whole, as training does, does not).

    All of them: the archive concatenates the rushes in order, and so does the
    extraction. One file short and every timestamp after the hole is wrong,
    which is worse than no proposal at all -- so a partial set is refused.

    The frame rate is probed from the first rush: the application files no
    rate for a rush.
    """
    from game_autoedit.data.audio import probe_fps

    paths = list(game.rushes)
    if not paths:
        return AudioSource((), reason="no rush declared")
    if game.segmented and not allow_trim:
        return AudioSource(
            (), reason="game taken from a longer rush: its archive is needed"
        )

    missing = [path.name for path in paths if not FileEntry(path).on_disk]
    if missing:
        return AudioSource(
            (), reason=f"rush missing from the disk: {', '.join(missing)}"
        )

    return AudioSource(
        tuple(paths),
        fps=probe_fps(paths[0]) or DEFAULT_FPS,
        quality=RUSH_QUALITY,
        trim_start=game.trim_start,
        trim_end=game.trim_end,
    )


def _audio_source(game: GameEntry, quality: str) -> AudioSource:
    """Return the on-disk audio source of a game.

    The archive slot is tried under every name it has historically been filed
    under, so a master rendered before the "archive" quality existed is still
    found.
    """
    if quality == RUSH_QUALITY:
        return _rush_source(game)

    video = game.archive if quality == AUDIO_QUALITY else game.proxy
    if video is None:
        return AudioSource((), reason=f"no {quality} video attached")

    known: list[str] = []
    for candidate in _qualities_for(quality):
        video_file = video.get(candidate)
        if video_file is None:
            continue
        known.append(candidate)
        if video_file.on_disk:
            return AudioSource(
                (video_file.path,),  # type: ignore[arg-type]
                fps=video_file.fps or DEFAULT_FPS,
                quality=candidate,
            )

    if known:
        return AudioSource((), reason=f"file {'/'.join(known)} missing from the disk")
    return AudioSource((), reason=f"no {quality} file in the database")


def _labeled(
    game: GameEntry,
    source: AudioSource,
    cut: CutEntry | None,
    *,
    with_points: bool,
) -> LabeledGame:
    """Assemble the record of a game whose sources are resolved."""
    points: list[Segment] = []
    warnings: list[str] = []
    events: list[MatchEvent] = []
    if with_points and cut is not None:
        points, warnings = read_points(cut.points or (), source.fps)
        events = read_events(cut.overlays, source.fps)
    return LabeledGame(
        game_id=game.game_id,
        name=game.name,
        group=game.group,
        audio_sources=source.paths,
        fps=source.fps,
        quality=source.quality,
        # The pictures come from the audio source too, never from a proxy: a
        # proxy is an encode of an encode, made small to edit on, and loses
        # what the model would look at.
        video_sources=source.paths,
        points=tuple(points),
        point_warnings=tuple(warnings),
        cut_id=cut.cut_id if cut else 0,
        cut_type=cut.cut_type if cut else PREDICTED_CUT_TYPE,
        events=tuple(events),
        win_condition=game.win_condition,
        reviewed=bool(cut and cut.reviewed),
        trim_start=source.trim_start,
        trim_end=source.trim_end,
    )


def build_catalog(
    entries: Iterable[GameEntry], *, quality: str = AUDIO_QUALITY
) -> Catalog:
    """Sort the games into the usable ones and the rejected ones.

    Args:
        entries: every game that carries at least one cut.
        quality: which rendition to read audio from.

    Returns:
        The usable games, with their labels, and the rejected ones.
    """
    games: list[LabeledGame] = []
    rejected: list[Rejection] = []

    for game in entries:
        cuts = [cut for cut in game.cuts if is_human_cut(cut)]
        cut = pick_cut(cuts) if cuts else None
        if cut is None:
            reason = "no human cut"
        elif cut.points is None:
            reason = "no cut file"
        elif not has_points(cut.points):
            reason = "empty cut file"
        else:
            source = _audio_source(game, quality)
            if source.path is not None:
                games.append(_labeled(game, source, cut, with_points=True))
                continue
            reason = source.reason or "?"
        rejected.append(Rejection(game.game_id, game.name, game.group, reason))

    return Catalog(games=games, rejected=rejected)


def predictable_game(
    game: GameEntry,
    *,
    cut_id: int | None = None,
    quality: str = AUDIO_QUALITY,
) -> LabeledGame:
    """Return a game the model can be run on, whether or not it is labelled.

    `build_catalog` answers "what can I train on" and needs a cut with points
    in it. Proposing a cut is the other direction: the only requirement is an
    audio source on disk, and the cut the result will be written to is empty
    by definition -- so the record carries no points.

    The rushes it would be rendered from are read first, the archive only when
    they are not all on disk. That is the common case of the feature -- a
    tournament comes back from the field and its archives are a night of
    encoding away -- and it costs nothing in alignment: the archive is a plain
    concatenation of those same rushes, in the same order, cut to the game.

    Args:
        game: the game to run on.
        cut_id: the cut the proposal belongs to, recorded in its comment.
            Defaults to the game's best cut.
        quality: which rendition to read audio from. The rush fallback only
            applies to the archive, which is the only quality that has one;
            pass `RUSH_QUALITY` to go straight to the rushes.

    Returns:
        The game, with its sources resolved.

    Raises:
        UnusableGameError: the game carries no readable audio source.
    """
    if quality == AUDIO_QUALITY:
        # The rushes come first: they are there as soon as the game is, and
        # the proposal must not wait for a night of encoding. A game that is
        # part of a longer take is cut to its span.
        source = _rush_source(game, allow_trim=True)
        if source.path is None:
            archive = _audio_source(game, quality)
            source = (
                archive
                if archive.path is not None
                else AudioSource((), reason=f"{source.reason} ; {archive.reason}")
            )
    else:
        source = _audio_source(game, quality)
    if source.path is None:
        raise UnusableGameError(
            f"game {game.game_id}: {source.reason}. The model reads the audio of "
            f"the rushes, or else that of the archive: put the rushes back, or "
            f"generate the archive of this game."
        )

    cut = next((c for c in game.cuts if c.cut_id == cut_id), None) if cut_id else None
    if cut is None and game.cuts:
        cut = pick_cut(game.cuts)

    return _labeled(game, source, cut, with_points=False)
