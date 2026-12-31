"""Game model."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.db.models import OneToOneField
from django.utils.translation import gettext, gettext_lazy

from core.models.render_presets import PROXY_PRESETS
from jugger_video_manipulation.ffmpeg_utils import Trim

if TYPE_CHECKING:
    from core.models.render_queue.ffmpeg import (
        RenderQueueItemArchive,
        RenderQueueItemProxy,
    )
    from core.models.video import Video


class ArchiveAlreadyExistsError(ValidationError):
    """Raised when an archive render is requested but one already exists or is pending."""

    def __init__(self, message: str, archive_video_id: int | None) -> None:
        """Initialize with the conflicting archive video's id, if any."""
        super().__init__(message)
        self.archive_video_id = archive_video_id


class RushesMissingError(ValidationError):
    """Raised when an archive is to be rendered again but its rushes are gone.

    An archive is only ever encoded from the rushes: re-encoding the archive
    itself would lose quality for nothing.
    """


# The render qualities a thumbnail is best taken from, best first.
MINIATURE_QUALITIES = (
    "youtube",
    "high",
    "high_av1",
    "medium",
    "medium_av1",
    "low",
    "low_av1",
    "low_lrv",
)


class Game(models.Model):
    """Game model."""

    name = models.CharField(max_length=100)
    files = models.JSONField("Files")
    tournament = models.ForeignKey("core.Tournament", on_delete=models.CASCADE)
    team1 = models.ForeignKey(
        "core.Team", on_delete=models.SET_NULL, related_name="game_team1", null=True
    )
    team2 = models.ForeignKey(
        "core.Team", on_delete=models.SET_NULL, related_name="game_team2", null=True
    )
    # What the match is, shared by every cut of it: the render reads these for
    # the opening card and the scoreboard. `team1` is the team on the left at
    # kick-off, which is what tells the board whose point a `left` is.
    condition = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text=gettext_lazy(
            "Win condition, as free text, shown on the opening card."
        ),
    )
    sets_to_win = models.PositiveSmallIntegerField(null=True, blank=True)
    start_score = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            gettext_lazy(
                "Score when the recording starts, for a game already under way: "
                '{"team1": [10, 3], "team2": [8, 0]}, one number per set, the '
                "last one being the set in progress."
            )
        ),
    )

    # Where the match sits in the schedule: its terrain, its day, and its
    # place in that day. Together they make the game's number, TTJGG.
    field_number = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(99)],
        help_text=gettext_lazy("Field number, on 2 digits."),
    )
    day_number = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(9)],
        help_text=gettext_lazy("Day number, on 1 digit."),
    )
    game_number = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(99)],
        help_text=gettext_lazy("Number of the game in the day, on 2 digits."),
    )
    win_condition = models.CharField(
        max_length=30,
        blank=True,
        default="",
        help_text=gettext_lazy(
            "Win condition as a short code, like 1a10+2v: it goes into the "
            "name of the renders."
        ),
    )
    # A game played against the clock: its length in minutes. Empty when the
    # game is only won on points or sets.
    time_limit = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=gettext_lazy("Time limit, in minutes; empty if none."),
    )

    # Where the game lies in its rushes. A game used to be whole files; one
    # filmed in a day-long take is a part of them: from `source_start` in
    # the first file to `source_end` in the last. The game's timeline — its
    # cuts, proxy, archive and renders — starts at `source_start`.
    source_start = models.FloatField(
        default=0.0,
        help_text=gettext_lazy("Start of the game in the first file, in seconds."),
    )
    source_end = models.FloatField(
        null=True,
        blank=True,
        help_text=gettext_lazy(
            "End of the game in the last file, in seconds; empty: to the end."
        ),
    )

    json_file = models.FileField(upload_to="json_files", default="tt")
    slug = models.SlugField(default="", null=False)
    video_proxy = OneToOneField(
        "core.Video",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="game",
    )
    archive_video = models.ForeignKey(
        "core.Video",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="game_archive",
        help_text=gettext_lazy(
            "High-quality video used as the archive/master for the encodings "
            "of this game."
        ),
    )
    # The thumbnail and YouTube metadata of this match. A VideoMetadata no game
    # points at still works: it reads its video from the rendered dir.
    video_metadata = OneToOneField(
        "core.VideoMetadata",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="game",
    )

    class Meta:
        """Model metadata."""

        db_table = "game_edit_game"

    @property
    def json_file_path(self) -> Path:
        """Get the path to the json file."""
        return Path(self.json_file.path)

    def __str__(self) -> str:
        """To string representation."""
        return self.name

    @property
    def number(self) -> str:
        """Return the game's number, TTJGG: terrain, day, game of the day."""
        return f"{self.field_number:02d}{self.day_number}{self.game_number:02d}"

    def ensure_archive_video(self) -> Video:
        """Ensure this game has an archive video object and return it."""
        from core.models.video import Video

        if self.archive_video:
            return self.archive_video

        video = Video.objects.create(
            name=f"archive{self.name}",
        )

        self.archive_video = video
        self.save(update_fields=["archive_video"])

        return video

    def rush_files(self) -> list[Path]:
        """Return the game's rushes, in order, whether or not they are on disk."""
        base_path = Path(self.tournament.media_path) / "rushs"
        return [base_path / f for f in self.files]

    @property
    def rush_trim(self) -> Trim:
        """Return the part of the rushes the game is."""
        return Trim(start=self.source_start or 0.0, end=self.source_end)

    def trim_for(self, sources: list[Path]) -> Trim:
        """Return how to cut `sources` to the game's timeline.

        The rushes are cut to the game, and so are their light copies
        (`.LRV`: the same frames, the same length); anything else — the
        archive, which is already only the game — is read whole.
        """
        from core.utils.disk_rushes import lrv_of

        rushes = self.rush_files()
        given = [Path(p) for p in sources]
        if given in (rushes, [Path(lrv_of(str(r))) for r in rushes]):
            return self.rush_trim
        return Trim()

    def segment_duration(self, file_durations: list[float]) -> float:
        """Return the game's length, from the length of each of its rushes."""
        if not file_durations:
            return 0.0
        trim = self.rush_trim
        last = (
            file_durations[-1]
            if trim.end is None
            else min(trim.end, file_durations[-1])
        )
        if len(file_durations) == 1:
            return max(last - trim.start, 0.0)
        return max(
            file_durations[0] - trim.start + sum(file_durations[1:-1]) + last, 0.0
        )

    def get_source_files(self, *, force_rush: bool = False) -> list[Path]:
        """Retuns the source files to consider for encoding.

        If an archive video is set and exists, it will be used as the only source
        file, unless force_rush is set and the rush files are available, in which
        case the rush files are used instead.
        """
        rush_files = self.rush_files()

        if force_rush and all(f.exists() for f in rush_files):
            return rush_files

        if self.archive_video:
            try:
                return [self.archive_video.path_for_quality("archive")]
            except FileNotFoundError:
                pass

        return rush_files

    def get_miniature_source(self) -> Path:
        """Return the video a thumbnail frame and its chapters are read from.

        A cut render comes first: it is what gets published, so its frames and
        chapters are those of the video on YouTube. The latest cut wins, and in
        it the best quality on disk. Without any render, the archive then the
        proxy still give a frame of the match, without chapters.

        Raises:
        - FileNotFoundError if none of the game's videos has a file on disk.
        """
        from core.models.video import VideoFile, file_exists

        quality_rank = {
            quality: rank for rank, quality in enumerate(MINIATURE_QUALITIES)
        }
        renders = sorted(
            VideoFile.objects.filter(video__cut__game=self).values_list(
                "video__cut__pk", "quality", "path"
            ),
            key=lambda row: (-row[0], quality_rank.get(row[1], len(quality_rank))),
        )
        candidates = [path for _, _, path in renders]
        for video in (self.archive_video, self.video_proxy):
            if video is not None:
                candidates += [video_file.path for video_file in video.files.all()]

        for path in candidates:
            if path and file_exists(path):
                return Path(path)
        raise FileNotFoundError(f"Game {self.pk} has no video file on disk.")

    def publishable_render(self) -> Video | None:
        """Return the render a publication of this game is built from.

        The latest cut whose render holds a YouTube or high file on disk: it
        is the video that gets published, so the only one worth a thumbnail
        and a description. The file row is created when the render starts, so
        the disk is what says the render is done.
        """
        from core.models.video import Video

        renders = Video.objects.filter(cut__game=self).order_by("-cut__pk")
        return next(
            (
                video
                for video in renders.prefetch_related("files")
                if video.publishable_file()
            ),
            None,
        )

    def has_rushes_on_disk(self) -> bool:
        """Tell whether the game declares rushes and every one is on disk."""
        rushes = self.rush_files()
        return bool(rushes) and all(path.exists() for path in rushes)

    def has_archive_on_disk(self) -> bool:
        """Tell whether this game already has an archive file on disk.

        Any file attached to the archive video counts, whatever quality it is
        filed under. A game has one archive; the quality label only records
        which preset produced it, and renders enqueued by the batch command
        used to be filed as "high" while everything else used "archive".
        Looking at one label only made a game with the other look unarchived,
        which is how some games ended up with two.
        """
        if not self.archive_video:
            return False

        return any(
            video_file.exists_on_disk for video_file in self.archive_video.files.all()
        )

    def check_no_rush_coming(self) -> None:
        """Raise ValueError while an upload is still bringing one of the rushes.

        An encode started before the copy ends would read a missing file.
        """
        from core.utils.game_files import pending_rushes

        coming = pending_rushes(self)
        if coming:
            raise ValueError(
                gettext("Rushes still being copied to the storage: %(files)s")
                % {"files": ", ".join(coming)}
            )

    def ensure_video(self) -> None:
        """Create and attach a video if missing."""
        if self.video_proxy:
            return
        from core.models.video import Video

        self.video_proxy = Video.objects.create(name=self.name)
        self.save(update_fields=["video_proxy"])

    def get_json(self) -> dict[str, Any]:
        """Get the json file as a dict."""
        with self.json_file_path.open() as f:
            return cast(dict[str, Any], json.load(f))

    def set_json(self, json_data: dict[str, Any]) -> None:
        """Set the json file."""
        with self.json_file_path.open("w") as f:
            json.dump(json_data, f, indent=4)

    def enqueue_proxy_render(
        self,
        preset: str = "low",
    ) -> RenderQueueItemProxy:
        """Create a proxy render queue item handled by RenderQueueItemProxy.

        Behavior:
        - Always creates a queue item; rendering happens in the worker.
        - The queue item handles file generation and linking during execution.

        Raises:
        - ValueError if the preset is invalid or if no source files are available.
        """
        from core.models.render_queue.ffmpeg import RenderQueueItemProxy

        if preset not in PROXY_PRESETS:
            raise ValueError("Preset must be one of " + ", ".join(PROXY_PRESETS))
        # A proxy from the light copies does not read the rushes: they may
        # still be on their way.
        if preset != "low_lrv":
            self.check_no_rush_coming()
        self.ensure_video()

        return RenderQueueItemProxy.objects.create(
            game=self,
            preset=preset,
            status=RenderQueueItemProxy.Status.CREATED,
        )

    def enqueue_archive_render(
        self, *, preset: str | None = None, force: bool = False
    ) -> RenderQueueItemArchive:
        """Create a render queue item to generate the game archive.

        `preset` names an archive preset; it also becomes the VideoFile
        quality the result is filed under, so it must be one the archive
        knows. None means the archive default.

        Raises:
            ArchiveAlreadyExistsError: an archive is on disk or queued, and
                `force` is not set.
            RushesMissingError: `force` is set and a rush is not on disk.
        """
        from core.models.render_queue.ffmpeg import RenderQueueItemArchive

        preset = preset or RenderQueueItemArchive.DEFAULT_PRESET
        try:
            self.check_no_rush_coming()
        except ValueError as exc:
            raise RushesMissingError(str(exc)) from exc

        if force and not self.has_rushes_on_disk():
            raise RushesMissingError(
                gettext(
                    "The rushes of this game are not all on disk: "
                    "the archive cannot be rendered again."
                )
            )

        if not force and self.archive_video and self.has_archive_on_disk():
            raise ArchiveAlreadyExistsError(
                gettext(
                    "This game already has an archive. Use force=true to "
                    "regenerate it."
                ),
                self.archive_video_id,
            )

        existing_item = (
            RenderQueueItemArchive.objects.filter(
                game=self,
                preset=preset,
            )
            .exclude(
                status__in=[
                    RenderQueueItemArchive.Status.DONE,
                    RenderQueueItemArchive.Status.FAILED,
                ],
            )
            .first()
        )

        if existing_item and not force:
            raise ArchiveAlreadyExistsError(
                gettext(
                    "A render queue item for this game and preset already "
                    "exists. Use force=true to create a new one."
                ),
                self.archive_video_id,
            )
        return RenderQueueItemArchive.objects.create(
            game=self,
            preset=preset,
            status=RenderQueueItemArchive.Status.CREATED,
        )
