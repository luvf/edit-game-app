"""Serializers for the API."""

import json
import sys
from collections.abc import Iterable, Sequence
from pydoc import locate
from typing import Any, ClassVar, TypeVar, cast

from django.core.exceptions import ObjectDoesNotExist
from django.template.defaultfilters import slugify
from django.utils.translation import gettext
from rest_framework import serializers

from core.models.card import CardImport, CardTake, GameProposal, SplitPreview
from core.models.cut import Cut
from core.models.game import Game
from core.models.media import TmpImage, VideoMetadata, YTVideo
from core.models.render_queue.base import (
    RenderQueueItemBase as RenderQueueItem,
)
from core.models.tournament import Team, Tournament
from core.models.video import Video, VideoFile
from jugger_video_manipulation.scoreboard import StartScore, start_score

Model = (
    Cut
    | Game
    | Tournament
    | Team
    | TmpImage
    | VideoMetadata
    | YTVideo
    | RenderQueueItem
    | Video
)

T = TypeVar("T", bound=Model)


class HALMixin(serializers.ModelSerializer[T]):
    """Generate a HAL representation of a model.

    All links go in the `_links` field.
    Deletes the `url` field.
    """

    default_hal_embedded: ClassVar[dict[str, str]] = {}

    def __init__(
        self, *args: Any, hal_embedded: dict[str, str] | None = None, **kwargs: Any
    ) -> None:
        """Init."""
        super().__init__(*args, **kwargs)
        if hal_embedded is not None:
            self.hal_embedded = hal_embedded
        else:
            self.hal_embedded = self.default_hal_embedded

    def _build_links(
        self, data: dict[str, Any]
    ) -> dict[str, dict[str, str] | list[dict[str, str]]]:
        """Builds _links section of HAL format."""
        links: dict[str, dict[str, str] | list[dict[str, str]]] = {}

        if data.get("url"):
            links["self"] = {"href": data.pop("url")}

        for name, field in self.fields.items():
            if name == "url":
                continue

            is_link_field = isinstance(
                field,
                (
                    serializers.HyperlinkedIdentityField
                    | serializers.HyperlinkedRelatedField
                ),
            )

            if is_link_field and name in data:
                href_value = data.pop(name)
                if href_value is None:
                    continue

                if isinstance(href_value, (list | tuple)):
                    links[name] = [{"href": v} for v in href_value if v]
                else:
                    links[name] = {"href": href_value}
        return links

    def _resolve_serializer_class(
        self, serializer_cls: str
    ) -> None | type[serializers.Serializer[T]]:
        """Resolve class serializer class."""
        current_module = sys.modules[self.__module__]
        namespace = vars(current_module)
        cls = namespace.get(serializer_cls)
        if isinstance(cls, type) and issubclass(cls, serializers.Serializer):
            return cls
        cls = locate(serializer_cls)

        print(f"Unable to resolve {serializer_cls} ")
        return None

    def _build_embedded(
        self,
        instance: T,
        data: dict[str, Any],
        *,
        allowed: set[str] | None = None,
    ) -> dict[str, Any]:
        """Builds _ebmedded section of HAL format."""
        embedded: dict[str, Any] = {}

        for name, serializer_cls in (getattr(self, "hal_embedded", {}) or {}).items():
            if allowed is not None and name not in allowed:
                continue
            value = getattr(instance, name, None)
            if value is None:
                continue
            is_many_relation = (
                hasattr(value, "all")
                and callable(value.all)
                or isinstance(value, (list | tuple | set))
            )

            if is_many_relation and hasattr(value, "all"):
                value = value.all()

            try:
                serializer_ref = self._resolve_serializer_class(serializer_cls)
                if serializer_ref and issubclass(serializer_ref, HALMixin):
                    serializer = serializer_ref(
                        value,
                        hal_embedded={},
                        many=is_many_relation,
                        context=self.context,
                    )
                    embedded[name] = serializer.data
                    data.pop(name, None)
            except Exception as e:
                print(f"not able to create embedded object {name}, exception: {e}")

        return embedded

    def to_representation(self, instance: T) -> dict[str, Any]:
        """Generate the HAL representation."""
        data = super().to_representation(instance)
        request = self.context.get("request") if hasattr(self, "context") else None
        params = request.query_params if request is not None else {}
        no_embed = str(params.get("no_embed", "")).lower() in {"1", "true", "yes"}
        embed_param = str(params.get("embed", "")).strip()
        fields_param = str(params.get("fields", "")).strip()
        allowed_embeds = None
        if embed_param:
            allowed_embeds = {
                item.strip() for item in embed_param.split(",") if item.strip()
            }

        # Construction des liens
        links = self._build_links(data)
        if links:
            data["_links"] = links

        # Build the embedded objects
        if not no_embed:
            embedded = self._build_embedded(instance, data, allowed=allowed_embeds)
            if embedded:
                data["_embedded"] = embedded

        if fields_param:
            allowed_fields = {
                item.strip() for item in fields_param.split(",") if item.strip()
            }
            filtered: dict[str, Any] = {}
            for key, value in data.items():
                if key in allowed_fields or key in {"_links", "_embedded"}:
                    filtered[key] = value
            data = filtered

        return data


class VideoMetadataSerializer(
    HALMixin[VideoMetadata], serializers.HyperlinkedModelSerializer[VideoMetadata]
):
    """VideoMetadata serializer."""

    reset_url = serializers.HyperlinkedIdentityField(view_name="videometadata-reset")
    upload_description = serializers.HyperlinkedIdentityField(
        view_name="videometadata-upload-description"
    )
    upload_video = serializers.HyperlinkedIdentityField(
        view_name="videometadata-upload-video"
    )
    upload_miniature = serializers.HyperlinkedIdentityField(
        view_name="videometadata-upload-miniature"
    )
    find_ytvid = serializers.HyperlinkedIdentityField(
        view_name="videometadata-find-ytvid"
    )
    generate_miniature = serializers.HyperlinkedIdentityField(
        view_name="videometadata-generate-miniature"
    )
    linked_yt_videos = serializers.HyperlinkedIdentityField(
        view_name="videometadata-linked-yt-videos",
    )
    set_yt_video = serializers.HyperlinkedIdentityField(
        view_name="videometadata-set-yt-video",
    )
    reset_title_description = serializers.HyperlinkedIdentityField(
        view_name="videometadata-reset-title-description"
    )
    source_quality = serializers.SerializerMethodField()
    renders = serializers.SerializerMethodField()
    game_name = serializers.SerializerMethodField()
    yt_videos = serializers.SerializerMethodField()
    yt_target = serializers.SerializerMethodField()
    set_yt_target = serializers.HyperlinkedIdentityField(
        view_name="videometadata-set-yt-target"
    )
    #: What a list shows of the related rows, carried along: following each
    #: row's links cost a list three requests per line.
    team1_name = serializers.SerializerMethodField()
    team2_name = serializers.SerializerMethodField()
    miniature_url = serializers.SerializerMethodField()

    default_hal_embedded: ClassVar[dict[str, str]] = {
        "linked_yt_videos": "YTVideoSerializer",
        "tournament": "TournamentSerializer",
        "team1": "TeamSerializer",
        "team2": "TeamSerializer",
        "video": "VideoSerializer",
    }

    class Meta:
        """Meta."""

        model = VideoMetadata
        fields: Sequence[str] = [
            "url",
            "pk",
            "name",
            "tournament",
            "video",
            "source_quality",
            "renders",
            "game_name",
            "team1_name",
            "team2_name",
            "miniature_url",
            "yt_videos",
            "yt_target",
            "set_yt_target",
            "time_code",
            "time_seconds",
            "miniature_x_offset",
            "miniature_y_offset",
            "miniature_zoom",
            "base_image",
            "miniature_image",
            "team1",
            "team2",
            "video_name",
            "description",
            "publication_date",
            "reset_url",
            "upload_description",
            "upload_miniature",
            "upload_video",
            "find_ytvid",
            "generate_miniature",
            "linked_yt_videos",
            "set_yt_video",
            "reset_title_description",
        ]
        read_only_fields = ("video",)

    def get_source_quality(self, obj: VideoMetadata) -> str | None:
        """Return the quality of the render file the thumbnail is taken from.

        None while the metadata has no render with a YouTube or high file on
        disk: the thumbnail editor then refuses it.
        """
        source = obj.source_file(recorded=True)
        return source.quality if source is not None else None

    def get_yt_videos(self, obj: VideoMetadata) -> list[dict[str, Any]]:
        """Return the YouTube videos linked to this metadata, most recent first."""
        videos = sorted(
            obj.linked_yt_videos.all(),
            key=lambda video: (video.publication_date, video.pk),
            reverse=True,
        )
        return [yt_video_summary(video) for video in videos]

    def get_yt_target(self, obj: VideoMetadata) -> int | None:
        """Return the pk of the video a publication updates, None without one."""
        target = obj.target_yt_video()
        return target.pk if target is not None else None

    def get_team1_name(self, obj: VideoMetadata) -> str | None:
        """Return the name of the first team, if it has one."""
        return obj.team1.name if obj.team1 is not None else None

    def get_team2_name(self, obj: VideoMetadata) -> str | None:
        """Return the name of the second team, if it has one."""
        return obj.team2.name if obj.team2 is not None else None

    def get_miniature_url(self, obj: VideoMetadata) -> str | None:
        """Return the address of the generated miniature, None without one."""
        image = obj.miniature_image.image if obj.miniature_image else None
        if not image:
            return None
        request = self.context.get("request")
        url: str = image.url
        return str(request.build_absolute_uri(url)) if request else url

    def get_game_name(self, obj: VideoMetadata) -> str | None:
        """Return the name of the game this metadata publishes, if it has one."""
        game = getattr(obj, "game", None)
        return game.name if game is not None else None

    def get_renders(self, obj: VideoMetadata) -> dict[str, int]:
        """Count the render files of this metadata's video on disk, per quality."""
        if obj.video is None:
            return render_counts(())
        return render_counts(
            (video_file.quality, video_file.on_disk)
            for video_file in obj.video.files.all()
        )


class TmpImageSerializer(
    HALMixin[TmpImage], serializers.HyperlinkedModelSerializer[TmpImage]
):
    """TmpImage serializer."""

    class Meta:
        """Meta."""

        model = TmpImage
        fields: Sequence[str] = ["url", "pk", "name", "image"]


def yt_video_summary(video: YTVideo) -> dict[str, Any]:
    """Return what a page shows of a YouTube video: its channel, state and date."""
    return {
        "pk": video.pk,
        "title": video.title,
        "video_id": video.video_id,
        "channel": video.channel.name,
        "privacy_status": video.privacy_status,
        "scheduled": video.scheduled,
        "publication_date": video.publication_date,
        "missing": video.missing,
        "is_short": video.is_short,
    }


class YTVideoSerializer(
    HALMixin[YTVideo], serializers.HyperlinkedModelSerializer[YTVideo]
):
    """YTVideo serializer."""

    channel_name = serializers.ReadOnlyField(source="channel.name")

    default_hal_embedded: ClassVar[dict[str, str]] = {
        "linked_video": "VideoMetadataSerializer"
    }

    class Meta:
        """Meta."""

        model = YTVideo
        fields: Sequence[str] = [
            "url",
            "pk",
            "title",
            "video_id",
            "channel_name",
            "linked_video",
            "publication_date",
            "privacy_status",
            "scheduled",
        ]


class TournamentSerializer(
    HALMixin[Tournament], serializers.HyperlinkedModelSerializer[Tournament]
):
    """Tournament serializer."""

    games_count = serializers.SerializerMethodField()
    games = serializers.HyperlinkedIdentityField(view_name="tournament-games")
    sync_videos = serializers.HyperlinkedIdentityField(
        view_name="tournament-sync-videos"
    )
    youtube_update = serializers.HyperlinkedIdentityField(
        view_name="tournament-youtube-update"
    )
    archive_all_games = serializers.HyperlinkedIdentityField(
        view_name="tournament-archive-all-games"
    )
    video_metadatas = serializers.HyperlinkedIdentityField(
        view_name="tournament-videos"
    )
    rendered = serializers.HyperlinkedIdentityField(view_name="tournament-rendered")
    source_files = serializers.HyperlinkedIdentityField(
        view_name="tournament-source-files"
    )
    create_game = serializers.HyperlinkedIdentityField(
        view_name="tournament-create-game"
    )
    generate_games = serializers.HyperlinkedIdentityField(
        view_name="tournament-generate-games"
    )
    tournament_dir = serializers.CharField(write_only=True)

    default_hal_embedded: ClassVar[dict[str, str]] = {}

    class Meta:
        """Meta."""

        model = Tournament
        fields: Sequence[str] = [
            "url",
            "pk",
            "name",
            "short_name",
            "date",
            "games",
            "place",
            "JTR",
            "tugeny_link",
            "color",
            "slug",
            "generate_games",
            "create_game",
            "video_metadatas",
            "rendered",
            "source_files",
            "sync_videos",
            "youtube_update",
            "archive_all_games",
            "tournament_dir",
            "games_count",
        ]

    def get_games_count(self, obj: Tournament) -> int:
        """Return how many games the tournament has.

        The list annotates it in its one query; a tournament read on its own
        counts them.
        """
        annotated = getattr(obj, "annotated_games_count", None)
        return annotated if annotated is not None else obj.game_set.count()

    def create(self, validated_data: Any) -> Tournament:
        """Create a new tournament instance."""
        new_tournament = Tournament(
            name=validated_data.get("name"),
            short_name=validated_data.get("short_name", validated_data.get("name")),
            date=validated_data.get("date"),
            place=validated_data.get("place") or "",
            JTR=validated_data.get("JTR") or "",
            tugeny_link=validated_data.get("tugeny_link") or "",
            color=validated_data.get("color") or "#0000",
            slug=slugify(validated_data.get("name")),
            tournament_dir=validated_data.get("tournament_dir"),
        )
        new_tournament.save()
        return new_tournament


#: The render qualities counted as a finished, publishable render of a cut.
HIGH_RENDER_QUALITIES = (VideoFile.Quality.HIGH, VideoFile.Quality.HIGH_AV1)

#: Each render quality a page shows, from the file qualities it gathers: the
#: AV1 renders count with their h265 level.
RENDER_KINDS: dict[str, str] = {
    VideoFile.Quality.LOW: "low",
    VideoFile.Quality.LOW_AV1: "low",
    VideoFile.Quality.LOW_LRV: "low",
    VideoFile.Quality.MEDIUM: "medium",
    VideoFile.Quality.MEDIUM_AV1: "medium",
    VideoFile.Quality.HIGH: "high",
    VideoFile.Quality.HIGH_AV1: "high",
    VideoFile.Quality.YOUTUBE: "youtube",
}


def render_counts(files: Iterable[tuple[str, bool]]) -> dict[str, int]:
    """Count the render files on disk per kind: low, medium, high, youtube.

    `files` gives each file's quality and whether it is recorded on disk
    (`VideoFile.on_disk`). A render's file row exists before ffmpeg writes
    anything: only the files on disk count. Archives and other qualities are
    left out.
    """
    counts = dict.fromkeys(("low", "medium", "high", "youtube"), 0)
    for quality, on_disk in files:
        kind = RENDER_KINDS.get(quality)
        if kind is not None and on_disk:
            counts[kind] += 1
    return counts


class GameSerializer(HALMixin[Game], serializers.HyperlinkedModelSerializer[Game]):
    """Game serializer."""

    high_renders = serializers.SerializerMethodField()
    youtube_render = serializers.SerializerMethodField()
    renders = serializers.SerializerMethodField()

    cuts = serializers.HyperlinkedIdentityField(view_name="game-cuts")
    create_cut = serializers.HyperlinkedIdentityField(view_name="game-create-cut")
    generate_proxy = serializers.HyperlinkedIdentityField(
        view_name="game-generate-proxy"
    )
    create_archive = serializers.HyperlinkedIdentityField(
        view_name="game-create-archive"
    )
    ml_cut = serializers.HyperlinkedIdentityField(view_name="game-ml-cut")
    clean_youtube_renders = serializers.HyperlinkedIdentityField(
        view_name="game-clean-youtube-renders"
    )

    def get_high_renders(self, game: Game) -> int:
        """Count this game's cut renders in High h265 or High AV1, on disk.

        A render's file row is created as soon as its output path is worked
        out, before ffmpeg has written anything: a queued or failed render has
        a row and no file. Only the files recorded on disk count.
        """
        return VideoFile.objects.filter(
            video__cut__game=game, quality__in=HIGH_RENDER_QUALITIES, on_disk=True
        ).count()

    def get_youtube_render(self, game: Game) -> bool:
        """Tell whether a YouTube render of one of this game's cuts is on disk."""
        return VideoFile.objects.filter(
            video__cut__game=game, quality=VideoFile.Quality.YOUTUBE, on_disk=True
        ).exists()

    def get_renders(self, game: Game) -> dict[str, int]:
        """Count this game's cut renders on disk, per quality."""
        return render_counts(
            VideoFile.objects.filter(video__cut__game=game).values_list(
                "quality", "on_disk"
            )
        )

    def validate_source_start(self, value: float) -> float:
        """A game cannot start before its first file."""
        if value is None or value < 0:
            raise serializers.ValidationError(gettext("The start must be positive."))
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """A game that holds in one file ends after it starts."""
        attrs = super().validate(attrs)
        instance = self.instance
        files = attrs.get("files", instance.files if instance else [])
        start = attrs.get("source_start", instance.source_start if instance else 0.0)
        end = attrs.get("source_end", instance.source_end if instance else None)
        if end is not None and end <= 0:
            raise serializers.ValidationError(
                {"source_end": gettext("The end must be positive.")}
            )
        if end is not None and len(files or []) == 1 and end <= start:
            raise serializers.ValidationError(
                {"source_end": gettext("The end must come after the start.")}
            )
        return attrs

    def validate_start_score(self, value: Any) -> StartScore | None:
        """Pair the two teams' per-set scores, the shorter padded with zeros.

        Each team may be sent as a list or as text like `10-3`. Nothing on
        either side clears the starting score.
        """
        if value in (None, ""):
            return None
        if not isinstance(value, dict):
            msg = gettext('Expected {"team1": [...], "team2": [...]}.')
            raise serializers.ValidationError(msg)
        return start_score(value.get("team1"), value.get("team2"))

    default_hal_embedded: ClassVar[dict[str, str]] = {
        "tournament": "TournamentSerializer",
        "team1": "TeamSerializer",
        "team2": "TeamSerializer",
        "video_proxy": "VideoSerializer",
        "archive_video": "VideoSerializer",
    }

    class Meta:
        """Meta."""

        model = Game
        fields: Sequence[str] = [
            "url",
            "pk",
            "name",
            "files",
            "tournament",
            "team1",
            "team2",
            "condition",
            "sets_to_win",
            "start_score",
            "field_number",
            "day_number",
            "game_number",
            "win_condition",
            "time_limit",
            "source_start",
            "source_end",
            "json_file",
            "cuts",
            "high_renders",
            "youtube_render",
            "renders",
            "create_cut",
            "generate_proxy",
            "create_archive",
            "ml_cut",
            "clean_youtube_renders",
            "video_proxy",
            "archive_video",
            "video_metadata",
        ]


class CutSerializer(HALMixin[Cut], serializers.HyperlinkedModelSerializer[Cut]):
    """Cut serializer."""

    render = serializers.HyperlinkedIdentityField(view_name="cut-render")
    gen_from_file = serializers.HyperlinkedIdentityField(view_name="cut-gen-from-file")
    gen_from_rendered = serializers.HyperlinkedIdentityField(
        view_name="cut-gen-from-rendered"
    )
    has_curves = serializers.BooleanField(read_only=True)
    curves = serializers.HyperlinkedIdentityField(view_name="cut-curves")
    redecode = serializers.HyperlinkedIdentityField(view_name="cut-redecode")
    default_hal_embedded: ClassVar[dict[str, str]] = {
        "rendered_video": "VideoSerializer",
    }

    class Meta:
        """Meta."""

        model = Cut
        fields: Sequence[str] = [
            "url",
            "pk",
            "name",
            "type_cut",
            "json_file",
            "rendered_video",
            "game",
            "slug",
            "render",
            "gen_from_file",
            "gen_from_rendered",
            "has_curves",
            "curves",
            "redecode",
        ]

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        """Let json_file bypass FileField validation when it's raw JSON, not an upload.

        DRF's auto-generated FileField rejects any non-file value before
        `update()` ever runs, so a plain str/dict/list payload for json_file
        must be pulled out here and re-injected after the base validation.
        """
        raw_json_file = None
        if "json_file" in data and not hasattr(data.get("json_file"), "read"):
            data = data.copy()
            raw_json_file = data.pop("json_file")
        validated: dict[str, Any] = super().to_internal_value(data)
        if raw_json_file is not None:
            validated["json_file"] = raw_json_file
        return validated

    def update(self, instance: Cut, validated_data: dict[str, Any]) -> Cut:
        """Update a cut, handling JSON payloads for json_file."""
        json_file_value = validated_data.pop("json_file", None)

        # If the client sends JSON already parsed (dict/list), serialise it
        if isinstance(json_file_value, dict | list):
            json_file_value = json.dumps(json_file_value, ensure_ascii=False)

        # Special case: a string is received => turn it into a file
        if isinstance(json_file_value, str):
            try:
                json.loads(json_file_value)
            except json.JSONDecodeError as exc:
                raise serializers.ValidationError(
                    {"json_file": gettext("The content sent is not valid JSON.")}
                ) from exc

            instance.write_json_text(json_file_value)

        # Normal case: a real uploaded file is received
        elif json_file_value is not None:
            instance.json_file = json_file_value

        # Appliquer les autres champs
        for attr, value in validated_data.items():
            setattr(instance, attr, value)

        instance.save()
        return instance


#: Where the list's query joins each kind of job, from the base row.
_CONCRETE_PATHS = (
    ("renderqueueitemffmpeg", "renderqueueitemarchive"),
    ("renderqueueitemffmpeg", "renderqueueitemproxy"),
    ("renderqueueitemffmpeg", "renderqueueitemcut"),
    ("renderqueueitemgencut",),
    ("renderqueueitemmlcut",),
)


def _joined_concrete(obj: RenderQueueItem) -> RenderQueueItem | None:
    """Return the concrete job the query already joined, without a query.

    Only relations already loaded are followed: anything else is left to
    `concrete()`.
    """
    for path in _CONCRETE_PATHS:
        node: Any = obj
        for name in path:
            if not getattr(type(node), name).is_cached(node):
                node = None
                break
            try:
                node = getattr(node, name)
            except ObjectDoesNotExist:
                node = None
                break
        if node is not None:
            return cast(RenderQueueItem, node)
    return None


class RenderQueueItemSerializer(
    HALMixin[RenderQueueItem], serializers.HyperlinkedModelSerializer[RenderQueueItem]
):
    """Render queue serializer."""

    url = serializers.HyperlinkedIdentityField(view_name="renderqueue-detail")
    run = serializers.HyperlinkedIdentityField(view_name="renderqueue-run")
    reset = serializers.HyperlinkedIdentityField(view_name="renderqueue-reset")
    cut = serializers.SerializerMethodField()
    game = serializers.SerializerMethodField()
    cut_name = serializers.CharField(source="cut.name", read_only=True)
    game_name = serializers.CharField(source="game.name", read_only=True)
    metadata = serializers.SerializerMethodField()
    command = serializers.SerializerMethodField()

    @staticmethod
    def _concrete(obj: RenderQueueItem) -> RenderQueueItem:
        """Return the row's concrete job, read once for all its fields."""
        if "_serialized_concrete" not in obj.__dict__:
            obj.__dict__["_serialized_concrete"] = (
                _joined_concrete(obj) or obj.concrete()
            )
        return cast(RenderQueueItem, obj.__dict__["_serialized_concrete"])

    def get_metadata(self, obj: RenderQueueItem) -> str:
        """Return metadata for ffmpeg items, empty otherwise."""
        return self._concrete(obj).metadata

    def get_command(self, obj: RenderQueueItem) -> str:
        """Return the command stored on the job: nothing is built to show it."""
        return self._concrete(obj).command_parameters

    def get_cut(self, obj: RenderQueueItem) -> int | None:
        """Return the cut id for a queue item."""
        return obj.cut.pk if obj.cut else None

    def get_game(self, obj: RenderQueueItem) -> int | None:
        """Return the game id for a queue item."""
        return obj.game.pk if obj.game else None

    class Meta:
        """Meta."""

        model = RenderQueueItem
        fields: Sequence[str] = [
            "url",
            "run",
            "reset",
            "pk",
            "job_type",
            "cut",
            "cut_name",
            "game",
            "game_name",
            "metadata",
            "status",
            "priority",
            "command",
            "error",
            "created_at",
            "started_at",
            "finished_at",
        ]
        #: Only the priority is changed by hand; the rest follows the job.
        read_only_fields: Sequence[str] = [
            field for field in fields if field != "priority"
        ]


class TeamSerializer(HALMixin[Team], serializers.HyperlinkedModelSerializer[Team]):
    """Team serializer."""

    class Meta:
        """Meta."""

        model = Team
        fields: Sequence[str] = ["url", "pk", "name", "short_name", "image", "slug"]


class VideoSerializer(HALMixin[Video], serializers.HyperlinkedModelSerializer[Video]):
    """Video serializer."""

    owner_type = serializers.SerializerMethodField()
    files = serializers.SerializerMethodField()
    qualities = serializers.SerializerMethodField()

    class Meta:
        """Meta."""

        model = Video
        fields: Sequence[str] = [
            "pk",
            "url",
            "duration",
            "owner_type",
            "files",
            "qualities",
            "cut",
            "game",
        ]
        read_only_fields = fields

    def get_owner_type(self, obj: Video) -> str | None:
        """Return the type of the owner (game or cut)."""
        try:
            if obj.game:
                return "game"
        except AttributeError:
            pass
        try:
            if obj.cut:
                return "cut"
        except AttributeError:
            pass
        return None

    def get_files(self, obj: Video) -> dict[str, dict[str, Any]]:
        """Return physical files indexed by quality."""
        files: dict[str, dict[str, Any]] = {}

        for video_file in obj.files.all():
            url = video_file.url
            if len(url) > 0:
                files[video_file.quality] = {
                    "url": url,
                    "format": video_file.format,
                    "fps": video_file.fps,
                }

        return files

    def get_qualities(self, obj: Video) -> list[str]:
        """Return available qualities."""
        return list(obj.files.values_list("quality", flat=True).distinct())


class GameProposalSerializer(serializers.ModelSerializer["GameProposal"]):
    """A game the splitter sees in a take, in seconds on the take."""

    class Meta:
        """Meta."""

        model = GameProposal
        fields: Sequence[str] = ["pk", "start", "end", "confidence", "order", "game"]
        read_only_fields = fields


class CardTakeSerializer(serializers.ModelSerializer["CardTake"]):
    """One take of a card.

    Sent with bare file names; given back placed in the card's folder.
    """

    class Meta:
        """Meta."""

        model = CardTake
        fields: Sequence[str] = [
            "pk",
            "take",
            "files",
            "recorded_at",
            "duration",
            "file_durations",
            "size",
            "day_number",
            "field_number",
            "order",
            "analysis",
            "proposals",
            "urls",
            "durations",
            "curve",
            "lrv_urls",
            "lrv_files",
            "preview",
        ]
        read_only_fields: Sequence[str] = [
            "analysis",
            "proposals",
            "urls",
            "durations",
            "curve",
            "lrv_urls",
            "lrv_files",
        ]

    analysis = serializers.SerializerMethodField()
    #: The games guessed from the take's pictures before the card was sent.
    preview = serializers.UUIDField(write_only=True, required=False, allow_null=True)
    urls = serializers.SerializerMethodField()
    durations = serializers.SerializerMethodField()
    curve = serializers.SerializerMethodField()

    def get_urls(self, take: CardTake) -> list[str]:
        """Return where the player reads each chapter."""
        from core.utils.card_games import file_urls

        return file_urls(take)

    lrv_urls = serializers.SerializerMethodField()

    def get_lrv_urls(self, take: CardTake) -> list[str | None]:
        """Return where the player reads each chapter's light copy, if any."""
        from core.utils.game_files import rush_url

        tournament = take.card.tournament
        return [rush_url(tournament, name) if name else None for name in take.lrv_files]

    def get_durations(self, take: CardTake) -> list[float | None]:
        """Return each chapter's length, as recorded."""
        from core.utils.card_games import recorded_durations

        return recorded_durations(take)

    def get_curve(self, take: CardTake) -> list[float]:
        """Return the splitter's probability every few seconds, once analysed."""
        analysis = getattr(take, "analysis", None)
        return list(analysis.probabilities) if analysis is not None else []

    proposals = GameProposalSerializer(many=True, read_only=True)

    def get_analysis(self, take: CardTake) -> dict[str, Any] | None:
        """Return where the take's analysis stands, None when not queued."""
        analysis = getattr(take, "analysis", None)
        if analysis is None:
            return None
        return {
            "status": analysis.status,
            "done": analysis.done,
            "total": analysis.total,
            "device": analysis.device,
            "missing": analysis.missing,
            "error": analysis.error,
        }

    def validate_files(self, value: Any) -> list[str]:
        """A take has at least one file, each a plain file name."""
        from core.utils.game_files import FileActionError, safe_rush_name

        if not isinstance(value, list) or not value:
            raise serializers.ValidationError(gettext("A take has at least one file."))
        try:
            names = [safe_rush_name(str(name)) for name in value]
        except FileActionError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        if any("/" in name for name in names):
            raise serializers.ValidationError(gettext("File names, without a folder."))
        return names


def _give_preview(preview_id: Any, take: CardTake) -> None:
    """Tie a take to the preview of its pictures: its games come from it."""
    from core.models.card import SplitPreview
    from core.utils.split_preview import give_to_take

    preview = SplitPreview.objects.filter(pk=preview_id, take__isnull=True).first()
    if preview is None:
        return
    preview.take = take
    preview.save(update_fields=["take"])
    give_to_take(preview, take)


class SplitPreviewSerializer(serializers.ModelSerializer["SplitPreview"]):
    """The games a take's pictures show, before its card exists."""

    class Meta:
        """Meta."""

        model = SplitPreview
        fields: Sequence[str] = [
            "id",
            "samples",
            "status",
            "done",
            "device",
            "missing",
            "probabilities",
            "proposals",
            "error",
        ]
        read_only_fields: Sequence[str] = [
            "id",
            "status",
            "done",
            "device",
            "missing",
            "probabilities",
            "proposals",
            "error",
        ]

    def validate_samples(self, value: int) -> int:
        """A take of at least one sample, and not of days."""
        from core.utils.split_preview import MAX_SAMPLES

        if not 1 <= value <= MAX_SAMPLES:
            raise serializers.ValidationError(gettext("Number of instants refused."))
        return value


class CardImportSerializer(serializers.ModelSerializer["CardImport"]):
    """A card unloaded into a tournament.

    With its takes and where each of its files stands.
    """

    takes = CardTakeSerializer(many=True)
    progress = serializers.SerializerMethodField()

    class Meta:
        """Meta."""

        model = CardImport
        fields: Sequence[str] = [
            "pk",
            "tournament",
            "name",
            "folder",
            "field_number",
            "fields_per_take",
            "clock_offset",
            "renamed",
            "source",
            "proxy_preset",
            "created_at",
            "takes",
            "progress",
        ]
        read_only_fields: Sequence[str] = ["folder", "source", "created_at"]

    def get_progress(self, card: CardImport) -> dict[str, Any]:
        """Return where each file of the card stands."""
        from core.utils.card_import import card_progress

        return card_progress(card)

    def validate_takes(self, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """A card holds a take; no file is listed twice.

        Only at creation: an update leaves the takes as they were.
        """
        if self.instance is not None:
            return value
        if not value:
            raise serializers.ValidationError(gettext("A card has at least one take."))
        names = [name for take in value for name in take["files"]]
        if len(names) != len(set(names)):
            raise serializers.ValidationError(gettext("A file is listed twice."))
        return value

    def create(self, validated_data: dict[str, Any]) -> CardImport:
        """Create the card in a folder of its own, its takes' files in it."""
        from django.db import transaction

        from core.utils.disk_rushes import lrv_of

        takes = validated_data.pop("takes")
        tournament = validated_data["tournament"]
        with transaction.atomic():
            # A new card's files go to a sub-folder of its own, under their
            # names; the cards sent renamed `<folder>_<name>` keep theirs.
            validated_data["renamed"] = False
            card = CardImport.objects.create(
                folder=CardImport.free_folder(tournament.pk, validated_data["name"]),
                **validated_data,
            )
            for order, take in enumerate(takes):
                sent = take.pop("files")
                files = [card.file_name(name) for name in sent]
                # The camera's light copies, sent before the videos when the
                # PC has them: a `low_lrv` proxy is made from them.
                take["lrv_files"] = [card.file_name(lrv_of(name)) for name in sent]
                take.pop("order", None)
                take.pop("analysis", None)
                take.pop("proposals", None)
                take.pop("urls", None)
                preview = take.pop("preview", None)
                made = CardTake.objects.create(
                    card=card, files=files, order=order, **take
                )
                if preview is not None:
                    _give_preview(preview, made)
        return card

    def update(
        self, instance: CardImport, validated_data: dict[str, Any]
    ) -> CardImport:
        """Change the card's settings; its takes stay as they were sent."""
        validated_data.pop("takes", None)
        validated_data.pop("tournament", None)
        return super().update(instance, validated_data)
