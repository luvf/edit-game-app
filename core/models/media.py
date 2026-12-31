"""Media and YouTube-related models."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.files import File
from django.db import models
from django.db.models import Q
from django.utils.text import slugify

from core.models.tournament import Team, Tournament
from core.youtube_interaction.yt_interaction import (
    YOUTUBE_TITLE_MAX,
    YTInteraction,
    YtVideoMetadata,
    fit_title,
)
from jugger_video_manipulation.build_miniature import Rescale, generate_miniature
from jugger_video_manipulation.ffmpeg_utils import get_chapters
from jugger_video_manipulation.utils import get_frame, get_frame_at, get_ms_time

if TYPE_CHECKING:
    from collections.abc import Iterable

    from django.db.models.fields.related_descriptors import RelatedManager
    from PIL.Image import Image

    from core.models.game import Game
    from core.models.video import Video, VideoFile


class NoPublishableRenderError(ValueError):
    """A publication was asked for a video without a YouTube or high render."""


def match_label(team1: Team, team2: Team, tournament: Tournament) -> str:
    """Return `Team A vs Team B | Tournament Year`, as Juggertube reads it.

    Team and tournament names are kept as they are: the import matches them.
    The year is added unless the tournament's name already holds it.
    """
    name = tournament.name
    year = str(tournament.date.year)
    if not re.search(rf"\b{year}\b", name):
        name = f"{name} {year}"
    return f"{team1.name} vs {team2.name} | {name}"


def match_title(team1: Team, team2: Team, tournament: Tournament) -> str:
    """Return the public YouTube title of a match.

    `[Jugger]` is optional for the import: it is dropped before anything else
    when the title is too long for YouTube.
    """
    label = match_label(team1, team2, tournament)
    title = f"{label} [Jugger]"
    return title if len(title) <= YOUTUBE_TITLE_MAX else fit_title(label)


def source_video_path(
    tournament: Tournament,
    name: str,
    game: Game | None,
    video: Video | None = None,
) -> Path:
    """Return the video a thumbnail and its description are built from.

    A metadata's own render first: its YouTube or high file. A metadata made
    before it carried a render reads its game's videos, and an orphan one,
    made before games carried their metadata, the rendered dir.

    Raises:
        NoPublishableRenderError: the render has no such file on disk.
    """
    if video is not None:
        video_file = video.publishable_file()
        if video_file is None:
            raise NoPublishableRenderError(
                f"Video {video.pk} has no YouTube or high render on disk."
            )
        return video_file.real_path
    if game is not None:
        return game.get_miniature_source()
    return tournament.get_rendered_path() / name


class TmpImage(models.Model):
    """Model For a simple image in database."""

    name = models.CharField(max_length=100)
    date = models.DateField(auto_now_add=True)
    image = models.ImageField(upload_to="tmp", default="default.png")

    class Meta:
        """Model metadata."""

        db_table = "miniatures_tmpimage"

    def __str__(self) -> str:
        """Str representation."""
        return self.name

    @property
    def path(self) -> Path:
        """Path representation of the image object."""
        return Path(self.image.path)

    def delete(
        self,
        using: Any | None = None,
        keep_parents: bool = False,  # noqa: FBT001, FBT002
    ) -> tuple[int, dict[str, int]]:
        """Delete the image."""
        storage = self.image.storage
        if storage.exists(self.image.name):
            storage.delete(self.image.name)

        return super().delete(using=using, keep_parents=keep_parents)

    def from_pil(self, image: Image) -> None:
        """Get a PIL image and save it in the database."""
        blob = BytesIO()
        image.save(blob, "JPEG")

        self.image.save(self.name, File(blob), save=False)


#: The name of the channel everything was published on before there were more.
DEFAULT_CHANNEL_NAME = "JuggerParis"

#: The daily quota of the Google project, shared by every channel and user.
YOUTUBE_DAILY_QUOTA = 10_000

#: The uploads (`videos.insert`) a Google project may make a day, by default.
YOUTUBE_DAILY_UPLOADS = 100

#: The name of the key everything was done with before there were more.
DEFAULT_KEY_NAME = "default"

#: YouTube resets the quota at midnight, Pacific time.
QUOTA_TIMEZONE = ZoneInfo("America/Los_Angeles")


class YTApiKey(models.Model):
    """A Google project's OAuth client: the quota is spent on it.

    The daily quota belongs to the Google project, so it is counted per key,
    whatever channel or user made the call. Today there is one key, the
    default; a client who brings a Google project of their own gets another.
    A channel's OAuth token is only good for the client that issued it.
    Managed in the Django admin.
    """

    name = models.CharField(max_length=100, unique=True)
    #: The OAuth client file; empty for the `CLIENT_SECRET_FILE` environment.
    client_secret_file = models.CharField(max_length=255, blank=True, default="")
    #: What Google gives this project a day; counted, never enforced here.
    daily_quota = models.PositiveIntegerField(default=YOUTUBE_DAILY_QUOTA)
    #: The uploads Google lets this project make a day, counted apart.
    daily_uploads = models.PositiveIntegerField(default=YOUTUBE_DAILY_UPLOADS)
    #: The key a channel without one of its own uses.
    is_default = models.BooleanField(default=False)

    class Meta:
        """Model metadata."""

        ordering = ("-is_default", "name")

    def __str__(self) -> str:
        """To string representation."""
        return self.name

    @classmethod
    def default(cls) -> YTApiKey:
        """Return the default key, made on first use when there is none."""
        key = cls.objects.filter(is_default=True).first()
        if key is None:
            key, _ = cls.objects.get_or_create(
                name=DEFAULT_KEY_NAME, defaults={"is_default": True}
            )
        return key

    def _calls_today(self, now: datetime | None = None) -> models.QuerySet[YTApiCall]:
        """Return the calls made on this key since the quota day began."""
        calls = YTApiCall.objects.filter(at__gte=YTApiCall.quota_day_start(now))
        # The calls logged before there were keys belong to the default one.
        mine = Q(api_key=self)
        if self.is_default:
            mine |= Q(api_key__isnull=True)
        return calls.filter(mine)

    def used_today(self, now: datetime | None = None) -> int:
        """Return the quota units spent on this key since the quota day began.

        The uploads are not units: they have an allowance of their own.
        """
        calls = self._calls_today(now).exclude(method=YTInteraction.UPLOAD_METHOD)
        return calls.aggregate(total=models.Sum("units"))["total"] or 0

    def uploads_today(self, now: datetime | None = None) -> int:
        """Return the uploads made on this key since the quota day began."""
        return self._calls_today(now).filter(method=YTInteraction.UPLOAD_METHOD).count()


class YTChannelQuerySet(models.QuerySet["YTChannel"]):
    """Queries of the channels."""

    def usable_by(self, user: Any) -> YTChannelQuerySet:
        """Return the channels this user acts on: all for a superuser."""
        if not (user and user.is_authenticated):
            return self.none()
        if user.is_superuser:
            return self.all()
        return self.filter(users=user)


class YTChannel(models.Model):
    """A YouTube channel the videos are published on.

    YouTube gives the channel from the OAuth token: each channel keeps its
    own token file, made by signing in once with that channel. Managed in
    the Django admin.
    """

    name = models.CharField(max_length=100, unique=True)
    #: The YouTube id of the channel (`UC…`).
    channel_id = models.CharField(max_length=50, blank=True, default="")
    #: The OAuth token of the channel; empty for the default token file.
    token_file = models.CharField(max_length=255, blank=True, default="")
    #: The channel a video goes to when none is said.
    is_default = models.BooleanField(default=False)
    #: The key its calls are spent on; empty for the default key.
    api_key = models.ForeignKey(
        "YTApiKey",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="channels",
    )
    #: How the overlays of its videos look: colours, shape, where the
    #: scoreboard sits (see `jugger_video_manipulation.overlay_theme`). Empty:
    #: the default look.
    theme = models.JSONField(
        blank=True,
        default=dict,
        help_text=(
            "Overlay look, as JSON. Colours (#rrggbb or #rrggbbaa): ink, panel, "
            "edge, set_won, set_lost, rule, warning_bg, warning_ink, card_ground, "
            "card_tint. Sizes: "
            "score_size, name_size, logo_size, margin, radius, padding, gap, "
            "bar_height, warning_height. align: centre, left or right. "
            "position: top or bottom. Anything missing is the default look."
        ),
    )
    #: The users who may act on this channel (a user may have several).
    users = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="youtube_channels"
    )

    objects = YTChannelQuerySet.as_manager()

    class Meta:
        """Model metadata."""

        db_table = "miniatures_ytchannel"
        ordering = ("-is_default", "name")

    def __str__(self) -> str:
        """To string representation."""
        return self.name

    @classmethod
    def default(cls) -> YTChannel:
        """Return the default channel, made on first use when there is none."""
        channel = cls.objects.filter(is_default=True).first()
        if channel is None:
            channel, _ = cls.objects.get_or_create(
                name=DEFAULT_CHANNEL_NAME, defaults={"is_default": True}
            )
        return channel

    def key(self) -> YTApiKey:
        """Return the key this channel's calls are spent on."""
        return self.api_key or YTApiKey.default()

    def interaction(self) -> YTInteraction:
        """Connect to YouTube as this channel, logging the quota each call costs."""
        key = self.key()

        def log(method: str, units: int) -> None:
            YTApiCall.objects.create(
                channel=self, api_key=key, method=method, units=units
            )

        return YTInteraction(
            token_file=Path(self.token_file) if self.token_file else None,
            channel_id=self.channel_id or None,
            client_secret_file=(
                Path(key.client_secret_file) if key.client_secret_file else None
            ),
            on_call=log,
        )

    def refresh_estimate(self) -> int:
        """Return the quota units a re-read of this channel should cost.

        The channel, then its uploads 50 at a time, then their scheduled
        dates 50 at a time.
        """
        pages = max(1, -(-self.videos.count() // 50))
        return 1 + 2 * pages


def default_channel_pk() -> int:
    """Return the pk of the default channel: the default of `YTVideo.channel`."""
    # Reads the pk alone: migration 0045 calls this before later fields exist.
    pk = YTChannel.objects.filter(is_default=True).values_list("pk", flat=True).first()
    return pk if pk is not None else YTChannel.default().pk


class YTApiCall(models.Model):
    """A call made to the YouTube API, with the quota units it cost.

    YouTube does not tell the quota left: the calls made from here are
    counted instead, an estimate of the day's use.
    """

    at = models.DateTimeField(auto_now_add=True, db_index=True)
    channel = models.ForeignKey(
        YTChannel, on_delete=models.SET_NULL, null=True, related_name="api_calls"
    )
    #: The key the units were spent on; empty before there were keys.
    api_key = models.ForeignKey(
        YTApiKey, on_delete=models.SET_NULL, null=True, related_name="api_calls"
    )
    method = models.CharField(max_length=50)
    units = models.PositiveIntegerField()

    class Meta:
        """Model metadata."""

        db_table = "miniatures_ytapicall"

    @staticmethod
    def quota_day_start(now: datetime | None = None) -> datetime:
        """Return when the current quota day began: midnight, Pacific time."""
        local = (now or datetime.now(UTC)).astimezone(QUOTA_TIMEZONE)
        return local.replace(hour=0, minute=0, second=0, microsecond=0)

    @classmethod
    def used_today(cls, now: datetime | None = None) -> int:
        """Return the quota units spent from here, on every key, since the day began."""
        start = cls.quota_day_start(now)
        calls = cls.objects.filter(at__gte=start).exclude(
            method=YTInteraction.UPLOAD_METHOD
        )
        return calls.aggregate(total=models.Sum("units"))["total"] or 0


class VideoMetadataManager(models.Manager["VideoMetadata"]):
    """Manager for video medatada."""

    def create(self, **obj_data: Any) -> VideoMetadata:
        """Create a new VideoMetadata object, for a render that can be published.

        `video` is that render: it must hold a YouTube or high file on disk,
        which the thumbnail and the chapters are read from. A `game` given
        here gets the new metadata as its own.

        Raises:
            NoPublishableRenderError: `video` is missing or holds no such file.
        """
        game = cast("Game | None", obj_data.pop("game", None))
        video = cast("Video | None", obj_data.get("video"))
        if video is None or video.publishable_file() is None:
            raise NoPublishableRenderError(
                "A VideoMetadata needs a render with a YouTube or high file on disk."
            )
        tournament = cast(Tournament, obj_data["tournament"])
        team1, team2 = (
            cast(Team, obj_data["team1"]),
            cast(Team, obj_data["team2"]),
        )
        name = cast(str, obj_data["name"])
        _ = cast(float, obj_data["time_code"])

        obj_data["description"] = self.description(
            tournament, name, team1, team2, game=game, video=video
        )
        obj_data["video_name"] = match_title(team1, team2, tournament)

        obj_data["publication_date"] = datetime.combine(
            date=datetime.now(tz=UTC).date() - timedelta(days=1), time=time(hour=18)
        )

        video_metadata = super().create(**obj_data)
        if game is not None:
            game.video_metadata = video_metadata
            game.save(update_fields=["video_metadata"])
        return video_metadata

    @staticmethod
    def description(
        tournament: Tournament,
        name: str,
        team1: Team,
        team2: Team,
        game: Game | None = None,
        video: Video | None = None,
    ) -> str:
        """Generate the description."""
        description = [
            team1.name + " vs " + team2.name,
            "Refered by : ",
            str(tournament.date),
            "",
            tournament.tugeny_link,
            tournament.JTR,
            "",
        ]
        timecodes: list[str] = []
        for i, (start, _) in enumerate(
            get_chapters(source_video_path(tournament, name, game, video))
        ):
            timecodes.append(f"{get_ms_time(start) } Point {i + 1}")
        description += timecodes
        return "\n".join(description)


class VideoMetadata(models.Model):
    """Model for Video Metadata."""

    name = models.CharField(max_length=100)
    tournament = models.ForeignKey(
        "core.Tournament",
        on_delete=models.SET_NULL,
        null=True,
        related_name="video_metadatas",
    )
    # The render this metadata publishes: its YouTube or high file is what the
    # thumbnail frame and the chapters are read from. Empty only on metadata
    # made before it was required, which the thumbnail editor refuses.
    video = models.OneToOneField(
        "core.Video",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="video_metadata",
    )
    # Where the thumbnail frame is taken: `time_seconds` into the render when
    # set, else the legacy `time_code`, a fraction of the source's duration.
    time_code = models.FloatField(default=0)
    time_seconds = models.FloatField(null=True, blank=True)
    miniature_x_offset = models.FloatField(default=0)
    miniature_y_offset = models.FloatField(default=0)
    miniature_zoom = models.FloatField(default=1)
    base_image = models.ForeignKey(
        TmpImage, on_delete=models.SET_NULL, null=True, related_name="base_image"
    )
    miniature_image = models.ForeignKey(
        TmpImage, on_delete=models.SET_NULL, null=True, related_name="miniature"
    )
    team1 = models.ForeignKey(
        "core.Team", on_delete=models.SET_NULL, null=True, related_name="team1"
    )
    team2 = models.ForeignKey(
        "core.Team", on_delete=models.SET_NULL, null=True, related_name="team2"
    )
    #: The title on YouTube: at most the 100 characters it accepts.
    video_name = models.CharField(max_length=YOUTUBE_TITLE_MAX, blank=True)
    description = models.TextField(blank=True)
    publication_date = models.DateTimeField(blank=True, default=datetime.now)
    #: The YouTube video the publication goes to, among the linked ones. Empty
    #: for the most recent linked video.
    yt_target = models.ForeignKey(
        "core.YTVideo",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    if TYPE_CHECKING:
        YTlink: RelatedManager[YTVideo]

    objects = VideoMetadataManager()

    class Meta:
        """Model metadata."""

        db_table = "miniatures_videometadata"
        unique_together = ("name", "tournament")

    @property
    def linked_game(self) -> Game | None:
        """Return the game pointing at this metadata, None for an orphan."""
        return cast("Game | None", getattr(self, "game", None))

    def target_yt_video(self) -> YTVideo | None:
        """Return the YouTube video a publication updates.

        The one chosen, while it is still linked; else the most recent linked
        video. None without any.
        """
        linked = sorted(
            self.linked_yt_videos.all(),
            key=lambda video: (video.publication_date, video.pk),
            reverse=True,
        )
        for video in linked:
            if video.pk == self.yt_target_id:
                return video
        return linked[0] if linked else None

    def source_file(self, *, recorded: bool = False) -> VideoFile | None:
        """Return the render file the thumbnail is taken from, if there is one.

        `recorded` trusts the stored disk state, for a page; an action about
        to read the file looks at the disk.
        """
        if self.video is None:
            return None
        return self.video.publishable_file(recorded=recorded)

    def reset_metadata(self) -> None:
        """Make the description and the video name again, whatever they say.

        The teams are kept when both are set: they are what the texts are
        made from, and may have been chosen by hand. Only missing ones are
        read from the name.
        """
        if self.team1 is None or self.team2 is None:
            self.reset_teams()
        self.reset_description()
        self.reset_vid_name()
        self.save()

    def reset_teams(self) -> None:
        """Reset all both team."""
        teams = Team.identify_team(self.name)
        self.team1 = teams[0]
        self.team2 = teams[1]

    def reset_description(self) -> None:
        """Reset description."""
        if self.tournament is None or self.team1 is None or self.team2 is None:
            raise ValueError("Tournament, team1 and team2 are not set")
        self.description = VideoMetadata.objects.description(
            self.tournament,
            self.name,
            self.team1,
            self.team2,
            game=self.linked_game,
            video=self.video,
        )

    @property
    def upload_title(self) -> str:
        """Return the title of the first upload: the internal name.

        The public title, `video_name`, is sent afterwards, with the update
        made from the thumbnail editor.
        """
        return fit_title(self.name.strip())

    def reset_vid_name(self) -> None:
        """Reset the video public name name."""
        if self.tournament is None or self.team1 is None or self.team2 is None:
            raise ValueError("Tournament, team1 and team2 are not set")
        self.video_name = match_title(self.team1, self.team2, self.tournament)

    def delete(
        self,
        using: Any | None = None,
        keep_parents: bool = False,  # noqa: FBT001, FBT002
    ) -> tuple[int, dict[str, int]]:
        """Delete the miniature."""
        if self.miniature_image:
            self.miniature_image.delete()
        return super().delete(using=using, keep_parents=keep_parents)

    def __str__(self) -> str:
        """To string representation."""
        return self.name

    def make_metadata(self) -> dict[str, str]:
        """Generate Youtube video meteadata."""
        context = {}
        if self.team1 is None or self.team2 is None:
            raise ValueError("Teams are not set")

        if self.tournament is not None:
            context["vid_name"] = match_title(self.team1, self.team2, self.tournament)

        context["description"] = self.description
        context["pub_date"] = self.publication_date.strftime("%Y-%m-%dT%H:%M")

        return context

    def generate_miniature(self) -> None:
        """Generate the miniature image."""
        if self.tournament is None:
            raise ValueError("Tournament is not set")

        position = self.time_code if self.time_seconds is None else self.time_seconds
        base_file_name = "_".join(
            (self.tournament.slug, slugify(Path(self.name).stem), str(position))
        )

        if (
            self.base_image is not None
            and base_file_name + "_base.jpeg" != self.base_image.image.file
        ):
            self.base_image.delete()

        if (
            self.base_image is None
            or base_file_name + "_base.jpeg" != self.base_image.image.file
        ):
            source = source_video_path(
                self.tournament, self.name, self.linked_game, self.video
            )
            base_image = (
                get_frame(source, self.time_code)
                if self.time_seconds is None
                else get_frame_at(source, self.time_seconds)
            )
            self.base_image = TmpImage(name=base_file_name + "_base.jpeg")
            self.base_image.from_pil(base_image)
            self.base_image.save()
        else:
            base_image = self.base_image.image

        rescale = Rescale(
            x_offset=self.miniature_x_offset,
            y_offset=self.miniature_y_offset,
            zoom=self.miniature_zoom,
        )

        if self.team1 is None or self.team2 is None:
            raise ValueError("Teams are not set")
        new_miniature_image = generate_miniature(
            base_image=base_image,
            tournament_name=self.tournament.name,
            tournament_color=self.tournament.color,
            team1=self.team1.path,
            team2=self.team2.path,
            rescale=rescale,
        )

        if self.miniature_image is not None:
            self.miniature_image.delete()

        new_image_filename = base_file_name + "_thumbnail.jpeg"

        miniature_object = TmpImage(name=new_image_filename)
        miniature_object.from_pil(new_miniature_image)

        self.miniature_image = miniature_object
        miniature_object.save()
        self.save()


class YTVideoManager(models.Manager["YTVideo"]):
    """Manager for YTVideo."""

    def update_linked_video(self, tournament: Tournament | None = None) -> int:
        """Link the unlinked YouTube videos to the metadata they publish.

        A video goes to the metadata whose video name, or name, is its title
        (ignoring case), searched in `tournament` when given. Every video of
        that title is linked: the most recent is the target, unless one was
        chosen. A link already made is never touched.

        Returns how many videos were linked.
        """
        metadatas = VideoMetadata.objects.all()
        if tournament is not None:
            metadatas = metadatas.filter(tournament=tournament)
        free: dict[str, VideoMetadata] = {}
        for metadata in metadatas.order_by("-pk"):
            for key in (metadata.video_name, metadata.name):
                if key and key.strip():
                    free.setdefault(key.strip().lower(), metadata)

        linked = 0
        for video in self.filter(linked_video__isnull=True).order_by(
            "-publication_date", "-pk"
        ):
            match = free.get(video.title.strip().lower())
            if match is None:
                continue
            video.link_to(match)
            linked += 1
        return linked


#: YouTube calls a video a short up to three minutes, when it is vertical.
SHORT_MAX_SECONDS = 180
#: Without the shape, only this short a video is taken for a short.
SHORT_UNKNOWN_SHAPE_SECONDS = 60


def looks_like_short(title: str, duration: int | None, vertical: bool | None) -> bool:
    """Is this video a short? YouTube does not say it: guess it.

    A vertical video of three minutes or less, or tagged `#short(s)` in its
    title. Without the shape, only a minute or less counts.
    """
    if "#short" in title.lower():
        return True
    if duration is None:
        return False
    if vertical is None:
        return duration <= SHORT_UNKNOWN_SHAPE_SECONDS
    return vertical and duration <= SHORT_MAX_SECONDS


class YTVideo(models.Model):
    """Data Linking the real youtube video."""

    title = models.CharField(max_length=150, default="")
    video_id = models.CharField(max_length=50, unique=True)
    #: The channel the video is on.
    channel = models.ForeignKey(
        YTChannel,
        on_delete=models.PROTECT,
        default=default_channel_pk,
        related_name="videos",
    )
    linked_video = models.ForeignKey(
        VideoMetadata,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="linked_yt_videos",
    )
    publication_date = models.DateTimeField(default=date.today)
    privacy_status = models.CharField(max_length=150, default="")
    #: YouTube will publish it at `publication_date`: a scheduled private video.
    scheduled = models.BooleanField(default=False)
    #: Duration in seconds, and whether the picture is taller than wide.
    duration = models.PositiveIntegerField(null=True, blank=True)
    vertical = models.BooleanField(null=True, blank=True)
    #: YouTube no longer has it, or not for this channel's account: deleted.
    missing = models.BooleanField(default=False)

    objects = YTVideoManager()

    class Meta:
        """Model metadata."""

        db_table = "miniatures_ytvideo"

    def __str__(self) -> str:
        """To string representation."""
        return self.title

    @property
    def is_short(self) -> bool:
        """Is it a short? See `looks_like_short`."""
        return looks_like_short(self.title, self.duration, self.vertical)

    def update(self, data: dict[str, str]) -> None:
        """Update locally the video metadata."""
        self.title = data["title"]
        self.video_id = data["videoid"]
        if self.linked_video is not None:
            self.linked_video.description = data["description"]
        self.publication_date = data["date"]
        self.privacy_status = data["privacystatus"]

    def upload_description(self) -> None:
        """Met a jour le titre/description/statut de la video YouTube liee."""
        if not self.linked_video:
            return
        yt_interaction = self.channel.interaction()
        response = yt_interaction.update_video(YtVideoMetadata.from_ytvideo_model(self))
        self.title = response.title
        self.privacy_status = response.status
        self.publication_date = response.date
        self.save()

    def upload_miniature(self) -> None:
        """Met a jour uniquement la miniature (thumbnail) de la video YouTube liee."""
        if self.linked_video is None or self.linked_video.miniature_image is None:
            return
        self.channel.interaction().set_miniature(
            self.video_id, self.linked_video.miniature_image.path
        )
        self.save()

    @classmethod
    def youtube_update(
        cls,
        tournament: Tournament | None = None,
        *,
        channels: Iterable[YTChannel] | None = None,
        sync_local_videos: bool = False,
    ) -> None:
        """Read every video of `channels` (all of them) again from YouTube."""
        if channels is None:
            YTChannel.default()
            channels = YTChannel.objects.all()
        for channel in channels:
            cls._read_channel(channel, tournament, sync_local_videos=sync_local_videos)

    @classmethod
    def _read_channel(
        cls,
        channel: YTChannel,
        tournament: Tournament | None,
        *,
        sync_local_videos: bool,
    ) -> None:
        """Store what YouTube says of every video of `channel`.

        The uploads list misses the videos deleted since: those known here
        are asked for by id, and the ones YouTube does not give back are
        marked missing.
        """
        interaction = channel.interaction()
        seen: set[str] = set()
        for video in interaction.get_all_videos():
            seen.add(video.video_id)
            vid, _ = YTVideo.objects.get_or_create(
                video_id=video.video_id, defaults={"channel": channel}
            )
            vid.channel = channel
            vid.store(video)

            if sync_local_videos:
                filtered_videos_metadata = VideoMetadata.objects.filter(
                    (Q(name=vid.title) & Q(tournament=tournament))
                    | Q(video_name=vid.title)
                )

                if vid.linked_video is None and filtered_videos_metadata.exists():
                    vid.linked_video = filtered_videos_metadata[0]
            vid.save()
            vid.sync_schedule()

        unseen = {
            vid.video_id: vid for vid in channel.videos.exclude(video_id__in=seen)
        }
        if not unseen:
            return
        found = {
            video.video_id: video for video in interaction.read_videos(list(unseen))
        }
        for video_id, vid in unseen.items():
            if video_id in found:
                vid.store(found[video_id])
            else:
                vid.missing = True
            vid.save()
            vid.sync_schedule()

    def store(self, video: YtVideoMetadata) -> None:
        """Take what YouTube says now: a scheduled video may have gone public."""
        self.title = video.title
        self.publication_date = video.date
        self.privacy_status = video.status
        self.scheduled = video.scheduled
        self.duration = video.duration
        self.vertical = video.vertical
        self.missing = False

    def link_to(self, metadata: VideoMetadata | None) -> None:
        """Link this YouTube video to `metadata`, or unlink it with None.

        A metadata may have several YouTube videos, on one channel or more:
        the others stay linked. Unlinked, the video stops being the target of
        its former metadata.
        """
        previous = self.linked_video
        if previous is not None and previous != metadata:
            if previous.yt_target_id == self.pk:
                previous.yt_target = None
                previous.save(update_fields=["yt_target"])
        self.linked_video = metadata
        self.save(update_fields=["linked_video"])
        self.sync_schedule()

    def sync_schedule(self) -> None:
        """Give the linked metadata the publication YouTube has scheduled.

        The date set on YouTube wins over the one typed here: the next upload
        of the description would otherwise move the schedule back. With
        several linked videos, only the target's counts.
        """
        metadata = self.linked_video
        if not self.scheduled or metadata is None:
            return
        # Of several linked videos, only the target's schedule is the date.
        if metadata.target_yt_video() != self:
            return
        if metadata.publication_date != self.publication_date:
            metadata.publication_date = self.publication_date
            metadata.save(update_fields=["publication_date"])
