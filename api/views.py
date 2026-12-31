"""Api Views."""

import contextlib
import json
import mimetypes
import time
import urllib.parse
from datetime import timedelta
from http import HTTPMethod
from pathlib import Path
from typing import Any, ClassVar, cast
from xml.etree import ElementTree

from django.conf import settings
from django.core.files.base import ContentFile
from django.db.models import Count, Manager, Model, Q
from django.http import FileResponse, Http404
from django.urls import resolve
from django.utils.text import slugify
from django.utils.translation import gettext
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import BaseParser, JSONParser
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.rights import perm_name
from api.pagination import StandardResultsSetPagination
from api.permissions import PUBLIC
from api.serializers import (
    CardImportSerializer,
    CutSerializer,
    GameSerializer,
    RenderQueueItemSerializer,
    SplitPreviewSerializer,
    TeamSerializer,
    TmpImageSerializer,
    TournamentSerializer,
    VideoMetadataSerializer,
    VideoSerializer,
    YTVideoSerializer,
)
from core.models.card import CardImport, SplitPreview
from core.models.cut import Cut
from core.models.game import ArchiveAlreadyExistsError, Game, RushesMissingError
from core.models.media import (
    TmpImage,
    VideoMetadata,
    YTApiCall,
    YTApiKey,
    YTChannel,
    YTVideo,
)
from core.models.render_presets import YOUTUBE_PRESET
from core.models.render_queue.base import (
    RenderQueueItemBase as RenderQueueItem,
)
from core.models.render_queue.ffmpeg import RenderQueueItemArchive
from core.models.tournament import Team, Tournament
from core.models.video import Video
from core.utils.curves import DEFAULT_POINTS, CurvesUnreadableError, load_curves
from core.utils.dataset_utils import get_base_json
from core.utils.game_metadata import ensure_game_metadata
from core.utils.youtube_upload import UploadRefusedError, check_upload, queue_upload
from core.youtube_interaction.yt_interaction import YTInteraction
from game_autoedit.config import DEFAULT_FPS, Paths
from game_autoedit.data.catalog import UnusableGameError
from game_autoedit.service import redecode as redecode_cut
from jugger_video_manipulation.build_miniature import get_video_file_names

#: How long resetting a running job waits for its worker to stop it, in seconds.
RESET_WAIT_SECONDS = 5.0


class RawBytesParser(BaseParser):
    """Read a request body as bytes: one chunk of an uploaded file.

    Read straight from the stream, without Django's upload handlers, which
    would first copy it to the temporary folder.
    """

    media_type = "application/octet-stream"

    def parse(  # type: ignore[override]
        self,
        stream: Any,
        media_type: str | None = None,
        parser_context: Any = None,
    ) -> bytes:
        """Return the body."""
        _ = media_type, parser_context
        return stream.read() if stream is not None else b""


def _segment_bounds(data: Any, file_count: int) -> tuple[float, float | None]:
    """Read where a new game starts and ends in its files, in seconds.

    `source_start` defaults to 0 and `source_end` to the end of the last
    file. Raises ValueError for bounds that cannot be a game.
    """
    try:
        start = float(data.get("source_start") or 0)
        raw_end = data.get("source_end")
        end = float(raw_end) if raw_end not in (None, "") else None
    except (TypeError, ValueError) as exc:
        raise ValueError(gettext("source_start and source_end are seconds.")) from exc
    if start < 0 or (end is not None and end <= 0):
        raise ValueError(gettext("The start and the end must be positive."))
    if end is not None and file_count == 1 and end <= start:
        raise ValueError(gettext("The end must come after the start."))
    return start, end


def _upload_chunk(request: Request) -> tuple[bytes, int, int]:
    """Return the chunk a request carries, its offset and the file's size."""
    from core.utils.game_files import FileActionError

    data = request.data
    if not isinstance(data, bytes):
        raise FileActionError(gettext("The body must be application/octet-stream."))
    try:
        offset = int(request.query_params.get("offset", ""))
        total = int(request.query_params.get("total", ""))
    except ValueError as exc:
        raise FileActionError(gettext("offset and total are required.")) from exc
    return data, offset, total


def _first_with_pk[M: Model](manager: Manager[M], pk: str | int | None) -> M | None:
    """Return the row with this primary key, or None when there is none or no key."""
    return None if pk is None else manager.filter(pk=pk).first()


def _channel_forbidden() -> Response:
    """Answer that the user may not act on this YouTube channel."""
    return Response(
        {"detail": gettext("You may not act on this YouTube channel.")},
        status=status.HTTP_403_FORBIDDEN,
    )


def _upload_request(request: Request) -> tuple[YTChannel, str, bool] | Response:
    """Read the channel, the privacy and the confirmation of an upload request.

    Answers instead (a `Response`) when the channel is not one of the user's.
    """
    channel = (
        YTChannel.objects.usable_by(request.user)
        .filter(pk=_int_or_zero(request.data.get("channel")))
        .first()
    )
    if channel is None:
        return _channel_forbidden()
    privacy = str(request.data.get("privacy") or "private")
    confirm = str(request.data.get("confirm", "")).lower() in {"1", "true", "yes"}
    return channel, privacy, confirm


class _Body:
    """A request seen with another body: the `upload` object of a render."""

    def __init__(self, request: Request, data: dict[str, Any]) -> None:
        """Keep the user of the request and the body to read."""
        self.user = request.user
        self.data = data


def _int_or_zero(value: Any) -> int:
    """Return `value` as an int, 0 when it is not one."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _truthy(value: Any) -> bool:
    """Read a flag of a request body, a form or JSON."""
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _upload_refused(exc: UploadRefusedError) -> Response:
    """Answer that the upload cannot be asked for, and why."""
    already = exc.code in {
        "already_queued",
        "already_uploaded",
        "no_render",
        "no_teams",
    }
    return Response(
        {"detail": str(exc), "code": exc.code},
        status=status.HTTP_409_CONFLICT if already else status.HTTP_400_BAD_REQUEST,
    )


def _model_from_url[T: Model](url: str, model_cls: type[T]) -> T:
    path = urllib.parse.urlparse(url).path
    resolved_func, _, resolved_kwargs = resolve(path)
    obj = resolved_func.cls().get_queryset().get(pk=resolved_kwargs["pk"])
    if not isinstance(obj, model_cls):
        raise Http404
    return obj


def _tournament_metadatas(tournament: Tournament) -> list[VideoMetadata]:
    """Return every VideoMetadata of the tournament, most recent first.

    With or without a render: the page filters them itself, on
    `source_quality`, which says whether a YouTube or high file is on disk.
    Only those can have their thumbnail frame picked.
    """
    return list(
        VideoMetadata.objects.filter(tournament=tournament)
        .select_related("video", "game", "team1", "team2", "miniature_image")
        .prefetch_related("video__files", "linked_yt_videos__channel")
        .order_by("-publication_date", "-pk")
    )


class VideoMetadataViewSet(viewsets.ModelViewSet[VideoMetadata]):
    """Video Metadata viewset.

    Actions:
        - reset[PATCH]: resets all the metadata.
        - upload_description[PATCH]: updates the description of the linked YouTube video.
        - upload_miniature[PATCH]: updates only the miniature (thumbnail) of linked YouTube video.
        - find_ytvid[PATCH]: links this video to the first YTVideo found that matches.
        - linked_yt_videos[GET]: returns all the YTVideo linked to this VideoMetadata.
        - generate_miniature[POST]: generates the miniature.
        - reset_title_description[PATCH]: resets all the metadata and generates the miniature.

    """

    serializer_class = VideoMetadataSerializer
    queryset = VideoMetadata.objects.all()
    rights: ClassVar[dict[str, str]] = {
        "upload_description": "youtube_write",
        "upload_miniature": "youtube_write",
        "upload_video": "youtube_upload",
        "destroy": "delete_content",
    }

    @action(detail=True, methods=[HTTPMethod.PATCH], url_path="reset")
    def reset(self, request: Request, pk: str | None = None) -> Response:
        """Reinitialize the metadata."""
        _ = pk, request
        instance: VideoMetadata = self.get_object()
        instance.reset_metadata()

        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.PATCH], url_path="upload-description")
    def upload_description(self, request: Request, pk: str | None = None) -> Response:
        """Update the description of the linked YouTube video.

        Does Not update the Miniature..
        """
        _ = pk, request
        instance: VideoMetadata = self.get_object()
        yt_vid = instance.target_yt_video()
        if not yt_vid:
            return Response(
                {"detail": gettext("No YouTube resource linked to this video.")},
                status=404,
            )
        if yt_vid.channel_id is None or (
            not YTChannel.objects.usable_by(request.user)
            .filter(pk=yt_vid.channel_id)
            .exists()
        ):
            return _channel_forbidden()
        yt_vid.upload_description()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.PATCH], url_path="upload-miniature")
    def upload_miniature(self, request: Request, pk: str | None = None) -> Response:
        """Updates only the miniature (thumbnail) of linked YouTube video.

        Does Not update the title/description/status.
        """
        _ = pk, request
        instance: VideoMetadata = self.get_object()
        yt_vid = instance.target_yt_video()
        if not yt_vid:
            return Response(
                {"detail": gettext("No YouTube resource linked to this video.")},
                status=404,
            )
        if yt_vid.channel_id is None or (
            not YTChannel.objects.usable_by(request.user)
            .filter(pk=yt_vid.channel_id)
            .exists()
        ):
            return _channel_forbidden()
        yt_vid.upload_miniature()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="upload-video")
    def upload_video(self, request: Request, pk: str | None = None) -> Response:
        """Queue the upload of this video's render to a YouTube channel.

        Body: `channel` (a pk, among the user's), `privacy` (`private`, the
        default, or `unlisted`), and `confirm` to upload again a video that
        already has one on YouTube. The video is never published by it.
        """
        _ = pk
        instance: VideoMetadata = self.get_object()
        parsed = _upload_request(request)
        if isinstance(parsed, Response):
            return parsed
        channel, privacy, confirm = parsed
        try:
            job = queue_upload(instance, channel, privacy, confirm=confirm)
        except UploadRefusedError as exc:
            return _upload_refused(exc)
        return Response(
            RenderQueueItemSerializer(job, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=[HTTPMethod.PATCH], url_path="find-ytvid")
    def find_ytvid(self, request: Request, pk: str | None = None) -> Response:
        """Links this video to the first YTVideo found that matches.

        The match is made by the name of the video without the extension.
        """
        _ = pk, request
        instance: VideoMetadata = self.get_object()

        title_candidate_1 = (instance.name or "").split(".")[0]
        title_candidate_2 = instance.video_name or ""

        vid_qs = YTVideo.objects.filter(
            Q(linked_video__isnull=True)
            & (Q(title=title_candidate_1) | Q(title=title_candidate_2))
        )
        if vid_qs.exists():
            cast(YTVideo, vid_qs.first()).link_to(instance)

        return Response({})

    @action(detail=True, methods=[HTTPMethod.GET], url_path="linked_yt_videos")
    def linked_yt_videos(self, request: Request, pk: str | None = None) -> Response:
        """Return all the YouTube videos linked to this VideoMetadata."""
        _ = pk
        instance = self.get_object()
        qs = YTVideo.objects.filter(linked_video=instance).order_by(
            "-publication_date", "-pk"
        )
        serializer = YTVideoSerializer(qs, many=True, context={"request": request})
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.PATCH], url_path="set-yt-video")
    def set_yt_video(self, request: Request, pk: str | None = None) -> Response:
        """Add a link from the selected YouTube video to this VideoMetadata.

        The videos already linked stay: a metadata may have several. One is
        unlinked from the YouTube video itself (`yt_videos/{pk}/link`).
        """
        _ = pk
        instance: VideoMetadata = self.get_object()
        yt_video_url = request.data.get("yt_video")
        if yt_video_url in (None, ""):
            return Response(
                {"yt_video": "A YouTube video is needed."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        yt_video = _model_from_url(str(yt_video_url), YTVideo)
        yt_video.link_to(instance)

        serializer = YTVideoSerializer(yt_video, context={"request": request})
        return Response({"yt_video": serializer.data})

    @action(detail=True, methods=[HTTPMethod.POST], url_path="set-yt-target")
    def set_yt_target(self, request: Request, pk: str | None = None) -> Response:
        """Choose the linked YouTube video a publication updates.

        `yt_video` is the pk of one of its linked videos; empty goes back to
        the most recent one. Its scheduled date becomes the publication date.
        """
        _ = pk
        instance: VideoMetadata = self.get_object()
        video_pk = request.data.get("yt_video")
        if video_pk is None or video_pk == "":
            instance.yt_target = None
        else:
            video = instance.linked_yt_videos.filter(pk=video_pk).first()
            if video is None:
                return Response(
                    {"yt_video": "Not a YouTube video linked to this metadata."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            instance.yt_target = video
        instance.save(update_fields=["yt_target"])
        target = instance.target_yt_video()
        if target is not None:
            target.sync_schedule()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(
        detail=True,
        methods=[HTTPMethod.POST],
        url_path="generate_miniature",
    )
    def generate_miniature(self, request: Request, pk: str | None = None) -> Response:
        """Generate the miniature.

        - POST: generates the thumbnail (xoffset, yoffset, zoom)
                and returns the URLs + YT metadata.
        """
        _ = pk
        instance: VideoMetadata = self.get_object()
        if instance.source_file() is None:
            return Response(
                {
                    "detail": gettext(
                        "No youtube or high render on disk: the thumbnail is "
                        "taken from the published video."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        reset_metadata = False
        # Update the time code if given

        with contextlib.suppress(TypeError, ValueError):
            instance.miniature_x_offset = float(
                request.data.get("miniature_x_offset", instance.miniature_x_offset)
            )
            instance.miniature_y_offset = float(
                request.data.get("miniature_y_offset", instance.miniature_y_offset)
            )
            instance.miniature_zoom = float(
                request.data.get("miniature_zoom", instance.miniature_zoom)
            )
            instance.time_code = float(
                request.data.get("time_code", instance.time_code)
            )
        time_seconds = request.data.get("time_seconds")
        if time_seconds is not None:
            with contextlib.suppress(TypeError, ValueError):
                instance.time_seconds = float(time_seconds)
        with contextlib.suppress(KeyError, TypeError, ValueError, Http404):
            new_team = _model_from_url(request.data["team1"], Team)
            if new_team != instance.team1:
                reset_metadata = True
                instance.team1 = new_team
            new_team = _model_from_url(request.data["team2"], Team)
            if new_team != instance.team2:
                reset_metadata = True
                instance.team2 = new_team

        if reset_metadata:
            instance.reset_description()
            instance.reset_vid_name()
        instance.save()
        # Generate the thumbnail
        instance.generate_miniature()
        serializer = VideoMetadataSerializer(instance, context={"request": request})
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.PATCH], url_path="reset_title_description")
    def reset_title_description(
        self, request: Request, pk: str | None = None
    ) -> Response:
        """Trigger the generation of the metadata and return it."""
        _ = pk
        instance: VideoMetadata = self.get_object()
        instance.reset_metadata()
        serializer = VideoMetadataSerializer(instance, context={"request": request})
        return Response(serializer.data)


class TmpImageViewSet(viewsets.ModelViewSet[TmpImage]):
    """ViewSet for the temporary images."""

    serializer_class = TmpImageSerializer
    queryset = TmpImage.objects.all()


class YTVideoViewSet(viewsets.ModelViewSet[YTVideo]):
    """yt_video viewset.

    Actions:
        - overview[GET]: every video of the channel, one flat row each.
        - link_choices[GET]: the VideoMetadata a video can be linked to.
        - link[POST]: links a video to a VideoMetadata, or unlinks it.
        - refresh[POST]: reads every channel (or one) again from YouTube.
        - channels[GET]: the YouTube channels.
        - quota[GET]: the YouTube quota spent today, and what calls cost.
        - destroy[DELETE]: forgets the video here; YouTube keeps it.
    """

    serializer_class = YTVideoSerializer
    queryset = YTVideo.objects.all()
    rights: ClassVar[dict[str, str]] = {
        "list": "youtube_read",
        "retrieve": "youtube_read",
        "overview": "youtube_read",
        "channels": "youtube_read",
        "quota": "youtube_read",
        "link_choices": "youtube_read",
        "refresh": "youtube_refresh",
        "destroy": "delete_content",
    }

    @action(detail=False, methods=[HTTPMethod.GET], url_path="overview")
    def overview(self, request: Request) -> Response:
        """Return every YouTube video as a flat row, most recent first.

        `shared` is how many videos are linked to its metadata (2 and more:
        a duplicate), `is_target` whether the publication goes to this one.
        `suggestion` is, for an unlinked video, the metadata whose video name
        is its title, ignoring case: most likely the one it publishes.
        """
        by_title: dict[str, int] = {}
        chosen: dict[int, int | None] = {}
        for pk, video_name, target in VideoMetadata.objects.order_by("-pk").values_list(
            "pk", "video_name", "yt_target"
        ):
            chosen[pk] = target
            if video_name.strip():
                by_title.setdefault(video_name.strip().lower(), pk)

        videos = list(
            YTVideo.objects.filter(
                channel__in=YTChannel.objects.usable_by(request.user)
            )
            .select_related("channel", "linked_video", "linked_video__tournament")
            .order_by("-publication_date", "-pk")
        )
        # The videos of each metadata, most recent first: the first one is the
        # target unless another was chosen.
        linked: dict[int, list[int]] = {}
        for video in videos:
            if video.linked_video_id is not None:
                linked.setdefault(video.linked_video_id, []).append(video.pk)

        def is_target(video: YTVideo) -> bool:
            if video.linked_video_id is None:
                return False
            siblings = linked[video.linked_video_id]
            target = chosen.get(video.linked_video_id)
            return video.pk == (target if target in siblings else siblings[0])

        return Response(
            [
                {
                    "pk": video.pk,
                    "video_id": video.video_id,
                    "title": video.title,
                    "channel": video.channel_id,
                    "channel_name": video.channel.name,
                    "privacy_status": video.privacy_status,
                    "scheduled": video.scheduled,
                    "publication_date": video.publication_date,
                    "duration": video.duration,
                    "is_short": video.is_short,
                    "missing": video.missing,
                    "linked_video": video.linked_video_id,
                    "linked_name": (
                        (video.linked_video.video_name or video.linked_video.name)
                        if video.linked_video
                        else None
                    ),
                    "linked_tournament": (
                        video.linked_video.tournament.name
                        if video.linked_video and video.linked_video.tournament
                        else None
                    ),
                    "shared": len(linked.get(video.linked_video_id or 0, [])),
                    "is_target": is_target(video),
                    "suggestion": (
                        None
                        if video.linked_video_id
                        else by_title.get(video.title.strip().lower())
                    ),
                }
                for video in videos
            ]
        )

    @action(detail=False, methods=[HTTPMethod.GET], url_path="channels")
    def channels(self, request: Request) -> Response:
        """Return the YouTube channels, with what re-reading each one costs."""
        YTChannel.default()
        return Response(
            [
                {
                    "pk": channel.pk,
                    "name": channel.name,
                    "is_default": channel.is_default,
                    "videos": channel.videos.count(),
                    "refresh_units": channel.refresh_estimate(),
                }
                for channel in YTChannel.objects.usable_by(request.user)
            ]
        )

    @action(detail=False, methods=[HTTPMethod.GET], url_path="quota")
    def quota(self, request: Request) -> Response:
        """Return the YouTube quota spent today from here, and what calls cost.

        The quota belongs to the Google project, so it is counted per key:
        every channel using a key shares it. YouTube does not tell what is
        left; the calls made from here are counted instead. `used` and
        `limit` are those of the default key; `keys` has each key the user's
        channels spend on.
        """
        start = YTApiCall.quota_day_start()
        channels = YTChannel.objects.usable_by(request.user)
        default = YTApiKey.default()
        keys = {default.pk: default}
        for channel in channels:
            keys.setdefault(channel.key().pk, channel.key())
        return Response(
            {
                "used": default.used_today(),
                "limit": default.daily_quota,
                "uploads": default.uploads_today(),
                "uploads_limit": default.daily_uploads,
                "resets_at": start + timedelta(days=1),
                "keys": [
                    {
                        "pk": key.pk,
                        "name": key.name,
                        "is_default": key.is_default,
                        "used": key.used_today(),
                        "limit": key.daily_quota,
                        "uploads": key.uploads_today(),
                        "uploads_limit": key.daily_uploads,
                    }
                    for key in keys.values()
                ],
                "costs": {
                    "refresh": sum(channel.refresh_estimate() for channel in channels),
                    "upload_description": YTInteraction.COSTS["videos.update"],
                    "upload_miniature": YTInteraction.COSTS["thumbnails.set"],
                },
            }
        )

    @action(detail=False, methods=[HTTPMethod.GET], url_path="link_choices")
    def link_choices(self, request: Request) -> Response:
        """Return every VideoMetadata, newest tournament first, for linking."""
        _ = request
        metadatas = VideoMetadata.objects.select_related("tournament").order_by(
            "-tournament__date", "name"
        )
        return Response(
            [
                {
                    "pk": metadata.pk,
                    "name": metadata.name,
                    "video_name": metadata.video_name,
                    "tournament": (
                        metadata.tournament.name if metadata.tournament else ""
                    ),
                }
                for metadata in metadatas
            ]
        )

    @action(detail=True, methods=[HTTPMethod.POST], url_path="link")
    def link(self, request: Request, pk: str | None = None) -> Response:
        """Link the video to the VideoMetadata `video_metadata` (a pk), or none."""
        _ = pk
        video: YTVideo = self.get_object()
        metadata_pk = request.data.get("video_metadata")
        if metadata_pk is None or metadata_pk == "":
            video.link_to(None)
        else:
            try:
                metadata = VideoMetadata.objects.get(pk=int(metadata_pk))
            except (TypeError, ValueError, VideoMetadata.DoesNotExist):
                return Response(
                    {"video_metadata": "Unknown VideoMetadata."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            video.link_to(metadata)
        return Response({"pk": video.pk, "linked_video": video.linked_video_id})

    @action(detail=False, methods=[HTTPMethod.POST], url_path="refresh")
    def refresh(self, request: Request) -> Response:
        """Read every channel again, or the one `channel` (a pk) names.

        Titles, privacy and schedules. Costs quota: see `quota`.
        """
        channel_pk = request.data.get("channel")
        channels = YTChannel.objects.usable_by(request.user)
        if channel_pk:
            channels = channels.filter(pk=channel_pk)
            if not channels.exists():
                return _channel_forbidden()
        YTVideo.youtube_update(channels=channels)
        return Response({"status": "ok", "count": YTVideo.objects.count()})


class TournamentsViewSet(viewsets.ModelViewSet[Tournament]):
    """Tournament viewset.

    Actions:
        - games[GET]: returns the games associated with this tournament.
        - sync_videos[POST]:get the videos associated with this tournament.
        - videos[GET]: returns the videos associated with this tournament.
        - rendered[GET]: returns rendered filenames for this tournament.
        - source_files[GET]: returns source filenames from this tournament.
        - youtube_update[POST]: Trigger update of YouTube videos.
    """

    serializer_class = TournamentSerializer
    queryset = Tournament.objects.annotate(
        annotated_games_count=Count("game")
    ).order_by("-date")
    pagination_class = StandardResultsSetPagination
    rights: ClassVar[dict[str, str]] = {
        # What a visitor without an account sees: the tournaments, not their
        # games, files or disk space.
        "list": PUBLIC,
        "retrieve": PUBLIC,
        "create": "create_tournament",
        "destroy": "delete_content",
        "youtube_update": "youtube_write",
        "archive_all_games": "run_render",
        "archive": "run_render",
    }

    @action(detail=False, methods=[HTTPMethod.GET], url_path="storage")
    def storage(self, request: Request) -> Response:
        """Return the room each tournament takes on disk, keyed by its pk.

        Its games' rushes, archives, proxies and renders, and `other`: every
        other file of its folder. Apart from the list itself: it walks every
        tournament folder.
        """
        from core.utils.storage import storage_by_tournament

        _ = request
        return Response(
            {
                str(pk): found
                for pk, found in storage_by_tournament(Tournament.objects.all()).items()
            }
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="games")
    def games(self, request: Request, pk: str | None = None) -> Response:
        """Get the games associated with this tournament."""
        _ = pk, request
        tournament = self.get_object()
        qs = Game.objects.filter(tournament=tournament).order_by("-pk")
        serializer = GameSerializer(
            qs, many=True, context=self.get_serializer_context()
        )
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="generate_games")
    def generate_games(self, request: Request, pk: str | None = None) -> Response:
        """Generate a tournament's games for editing.

        it:
        - creates missing Games
        - generates default edits
        """
        _ = pk, request
        tournament: Tournament = self.get_object()
        _ = tournament.generate_games()

        game_qs = Game.objects.filter(tournament=tournament).order_by("-pk")
        game_ser = GameSerializer(
            game_qs, many=True, context=self.get_serializer_context()
        )
        return Response(
            {
                "games": game_ser.data,
            }
        )

    @action(detail=True, methods=[HTTPMethod.POST], url_path="create-game")
    def create_game(self, request: Request, pk: str | None = None) -> Response:
        """Create a single game from explicit teams and source files."""
        _ = pk
        tournament: Tournament = self.get_object()

        raw_files = request.data.get("files") or []
        if isinstance(raw_files, str):
            try:
                raw_files = json.loads(raw_files)
            except json.JSONDecodeError:
                raw_files = [raw_files]
        if not isinstance(raw_files, list):
            return Response(
                {"status": "failed", "error": gettext("files must be a list.")},
                status=400,
            )

        filenames = [
            Path(str(file_name)).name
            for file_name in raw_files
            if str(file_name).strip()
        ]
        filenames = list(dict.fromkeys(filenames))
        if not filenames:
            return Response(
                {"status": "failed", "error": gettext("files is required.")}, status=400
            )
        game_name = str(request.data.get("name"))
        try:
            source_start, source_end = _segment_bounds(request.data, len(filenames))
        except ValueError as exc:
            return Response({"status": "failed", "error": str(exc)}, status=400)

        # Several games of a day-long take share its files: one is the same
        # game only if it also starts and ends at the same place.
        existing_game = Game.objects.filter(
            tournament=tournament,
            files=filenames,
            source_start=source_start,
            source_end=source_end,
        ).first()
        if existing_game is not None:
            serializer = GameSerializer(
                existing_game, context=self.get_serializer_context()
            )
            return Response(serializer.data)

        slug = slugify(f"{tournament.short_name}-{game_name}-{len(filenames)}")
        if not slug:
            slug = slugify(game_name)

        base_json = json.loads(get_base_json())
        base_json["team1"] = ""
        base_json["team2"] = ""
        base_json["dir"] = str(tournament.media_path)
        base_json["files"] = filenames
        base_json["filename"] = f"{slug}.json"

        game = Game(
            name=game_name,
            files=filenames,
            tournament=tournament,
            slug=slug,
            source_start=source_start,
            source_end=source_end,
        )
        content = ContentFile(json.dumps(base_json, indent=4).encode("utf-8"))
        game.json_file.save(f"{slug}.json", content, save=False)
        game.save()

        serializer = GameSerializer(game, context=self.get_serializer_context())
        return Response(serializer.data, status=201)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="sync_videos")
    def sync_videos(self, request: Request, pk: str | None = None) -> Response:
        """Synchronize the tournament's games with VideoMetadata.

        It:
        - creates the missing VideoMetadata, one per game, on the game's render
        - generates its default miniature from that render
        - gives its render to a metadata made before one was required
        - actualizes the linked YT videos

        The video files are re-checked first: files copied to the tournament's
        directory after it moved (an archive done before the copy ended) are
        found again, and the renders they hold count.

        A game is skipped while its teams are not both set or while it has no
        render with a YouTube or high file on disk: the thumbnail and the
        chapters are read from it. `skipped` tells which and why. The orphan
        VideoMetadata, made from the rendered dir, are left as they are.
        """
        _ = pk, request
        tournament: Tournament = self.get_object()
        tournament.refresh_video_files()

        created_names = []
        attached_names = []
        skipped = []
        games = Game.objects.filter(tournament=tournament).select_related(
            "team1", "team2", "video_metadata"
        )
        for game in games.order_by("pk"):
            outcome, _, reason = ensure_game_metadata(game)
            if outcome == "created":
                created_names.append(game.name)
            elif outcome == "attached":
                attached_names.append(game.name)
            elif outcome == "skipped":
                skipped.append({"game": game.name, "reason": reason})

        # Update the YT links to the tournament's VideoMetadata
        YTVideo.objects.update_linked_video(tournament)

        # Return the current state
        vids_ser = VideoMetadataSerializer(
            _tournament_metadatas(tournament),
            many=True,
            context=self.get_serializer_context(),
        )
        return Response(
            {
                "created": created_names,
                "attached": attached_names,
                "skipped": skipped,
                "videos": vids_ser.data,
            }
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="videos")
    def videos(self, request: Request, pk: str | None = None) -> Response:
        """Get the videos associated with this tournament."""
        _ = pk, request
        tournament = self.get_object()
        serializer = VideoMetadataSerializer(
            _tournament_metadatas(tournament),
            many=True,
            context=self.get_serializer_context(),
        )
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.GET], url_path="rendered")
    def rendered(self, request: Request, pk: str | None = None) -> Response:
        """List rendered filenames for this tournament."""
        _ = pk, request
        tournament = self.get_object()
        rendered_dir = tournament.get_rendered_path().absolute()
        if not rendered_dir.exists():
            return Response([])
        files = get_video_file_names(rendered_dir)
        names = sorted({file.name for file in files})
        return Response(names)

    @action(detail=True, methods=[HTTPMethod.GET], url_path="source-files")
    def source_files(self, request: Request, pk: str | None = None) -> Response:
        """List the rushes of this tournament, in shooting order.

        Ordered from their names (`jugger_video_manipulation.rush_names`):
        GoPro takes by video then chapter, then any other file. The folder
        is listed once, no file is looked at on its own.
        """
        from jugger_video_manipulation.rush_names import list_rushes

        _ = pk, request
        tournament = self.get_object()
        rushs_dir = (tournament.media_path / "rushs").absolute()
        try:
            return Response(list_rushes(rushs_dir))
        except (FileNotFoundError, NotADirectoryError):
            return Response([])

    @action(detail=True, methods=[HTTPMethod.GET], url_path="source-file")
    def source_file(
        self, request: Request, pk: str | None = None
    ) -> FileResponse | Response:
        """Stream one source file from the tournament rushs directory."""
        _ = pk
        tournament = self.get_object()
        filename = str(
            request.query_params.get("filename") or request.data.get("filename") or ""
        ).strip()
        if not filename:
            return Response(
                {"status": "failed", "error": gettext("filename is required.")},
                status=400,
            )

        from core.utils.game_files import FileActionError, safe_rush_name

        try:
            safe_name = safe_rush_name(filename)
        except FileActionError:
            return Response(
                {"status": "failed", "error": gettext("Invalid filename.")}, status=400
            )
        rushs_dir = (tournament.media_path / "rushs").resolve()
        source_path = (rushs_dir / safe_name).resolve()
        try:
            source_path.relative_to(rushs_dir)
        except ValueError:
            return Response(
                {"status": "failed", "error": gettext("Invalid filename.")}, status=400
            )
        if not source_path.exists():
            raise Http404

        content_type, _ = mimetypes.guess_type(str(source_path))
        return FileResponse(
            source_path.open("rb"),
            content_type=content_type or "application/octet-stream",
        )

    @action(
        detail=True,
        methods=[HTTPMethod.GET, HTTPMethod.POST, HTTPMethod.DELETE],
        url_path="upload-rush",
        parser_classes=[RawBytesParser, JSONParser],
    )
    def upload_rush(self, request: Request, pk: str | None = None) -> Response:
        """Upload a rush into the tournament's rush folder, chunk by chunk.

        `?name=` names the file. GET tells how much the server already holds,
        with a fingerprint of its end, to resume; POST appends the body at
        `?offset=` of a file of `?total=` bytes, checked against the SHA-256
        of an `X-Chunk-Sha256` header; DELETE drops an unfinished upload.
        The chunks land on the local disk; once ffprobe reads the complete
        file, a background copy puts it in the rush folder (see
        `core.utils.rush_upload`). A rush already there is never replaced.
        """
        from core.utils.game_files import FileActionError
        from core.utils.rush_upload import (
            ChunkChecksumError,
            UnreadableUploadError,
            UploadOffsetError,
            cancel_upload,
            upload_status,
            write_chunk,
        )

        _ = pk
        tournament: Tournament = self.get_object()
        name = str(request.query_params.get("name") or "")
        try:
            if request.method == HTTPMethod.GET:
                return Response(upload_status(tournament, name))
            if request.method == HTTPMethod.DELETE:
                cancel_upload(tournament, name)
                return Response(status=status.HTTP_204_NO_CONTENT)
            data, offset, total = _upload_chunk(request)
            checksum = request.headers.get("X-Chunk-Sha256")
            return Response(
                write_chunk(tournament, name, offset, total, data, checksum)
            )
        except UploadOffsetError as exc:
            return Response(
                {"detail": str(exc), "received": exc.received},
                status=status.HTTP_409_CONFLICT,
            )
        except (ChunkChecksumError, UnreadableUploadError) as exc:
            return Response(
                {"detail": str(exc)}, status=status.HTTP_422_UNPROCESSABLE_ENTITY
            )
        except FileActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=[HTTPMethod.GET], url_path="rush-lookup")
    def rush_lookup(self, request: Request, pk: str | None = None) -> Response:
        """Tell what the database knows of a file about to be uploaded.

        `?name=`, and `?size=&head=&tail=`: its size and the SHA-256 of its
        first and last MB. Says whether the tournament has a rush of that
        name, and which recorded rushes, here or elsewhere, have the same
        fingerprint. Reads the database only.
        """
        from core.utils.game_files import FileActionError
        from core.utils.rush_upload import lookup

        _ = pk
        params = request.query_params
        try:
            size = int(params.get("size") or 0) or None
            return Response(
                lookup(
                    self.get_object(),
                    str(params.get("name") or ""),
                    size,
                    str(params.get("head") or ""),
                    str(params.get("tail") or ""),
                )
            )
        except (FileActionError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="upload-retry")
    def upload_retry(self, request: Request, pk: str | None = None) -> Response:
        """Try again to copy a received upload, `?name=`, into its folder."""
        from core.utils.game_files import FileActionError
        from core.utils.rush_upload import retry_transfer

        _ = pk
        try:
            upload = retry_transfer(
                self.get_object(), str(request.query_params.get("name") or "")
            )
        except FileActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response({"name": upload.name, "status": upload.status})

    @action(detail=True, methods=[HTTPMethod.POST], url_path="youtube-update")
    def youtube_update(self, request: Request, pk: str | None = None) -> Response:
        """Trigger update of YouTube videos for this tournament (titles/info on the YT side)."""
        _ = pk
        tournament: Tournament = self.get_object()
        YTVideo.youtube_update(
            tournament, channels=YTChannel.objects.usable_by(request.user)
        )
        return Response({"status": "ok"})

    @action(detail=True, methods=[HTTPMethod.POST], url_path="archive_all_games")
    def archive_all_games(self, request: Request, pk: str | None = None) -> Response:
        """Queue an archive render for every game of this tournament.

        A game that already has an archive (or a pending archive job) is left
        alone rather than failing the whole batch: the caller gets the list of
        what was queued and what was skipped.
        """
        _ = pk
        tournament: Tournament = self.get_object()
        preset = request.data.get("preset") or RenderQueueItemArchive.DEFAULT_PRESET
        force = bool(request.data.get("force", False))

        queued: list[int] = []
        skipped: list[int] = []
        for game in Game.objects.filter(tournament=tournament).order_by("pk"):
            try:
                item = game.enqueue_archive_render(preset=preset, force=force)
            except (ArchiveAlreadyExistsError, RushesMissingError):
                skipped.append(game.pk)
            else:
                queued.append(item.pk)

        return Response(
            {
                "status": "ok",
                "preset": preset,
                "queued": queued,
                "skipped": skipped,
            }
        )


class GameViewSet(viewsets.ModelViewSet[Game]):
    """Game viewset.

    Actions:
        - cuts[GET]: returns the cuts associated with this game.
    """

    serializer_class = GameSerializer
    queryset = Game.objects.all()
    rights: ClassVar[dict[str, str]] = {
        "destroy": "delete_content",
        "delete_rush": "delete_content",
        "delete_archive": "delete_content",
        "delete_proxy": "delete_content",
        "delete_render": "delete_content",
        "clean_youtube_renders": "delete_content",
        "generate_proxy": "run_render",
        "ml_cut": "run_ml_cut",
        "create_archive": "run_render",
    }

    def retrieve(self, request: Request, *args: object, **kwargs: object) -> Response:
        """Return a single game with a normalized proxy reference."""
        _ = request
        _ = args
        _ = kwargs
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @action(detail=False, methods=[HTTPMethod.GET], url_path="overview")
    def overview(self, request: Request) -> Response:
        """Return every game as one flat row, for the page that lists them all.

        The tournament page follows five links per game; over every game that
        is thousands of requests. Here the counts and the presence of each
        rendition come from a handful of queries, and the links the bulk
        actions need ride along with each row.
        """
        from django.db.models import Exists, OuterRef
        from rest_framework.reverse import reverse

        from api.serializers import RENDER_KINDS, render_counts
        from core.models.video import VideoFile

        def has_files(relation: str) -> Exists:
            return Exists(VideoFile.objects.filter(video=OuterRef(relation)))

        games = (
            Game.objects.select_related("tournament", "team1", "team2")
            .annotate(
                cut_count=Count("cuts", distinct=True),
                ml_cut_count=Count(
                    "cuts", filter=Q(cuts__type_cut="ML"), distinct=True
                ),
                has_proxy=has_files("video_proxy"),
                has_archive=has_files("archive_video"),
            )
            .order_by("tournament__name", "day_number", "field_number", "game_number")
        )
        files_by_game: dict[int, list[tuple[str, bool]]] = {}
        for game_id, quality, on_disk in VideoFile.objects.filter(
            video__cut__game__isnull=False, quality__in=list(RENDER_KINDS)
        ).values_list("video__cut__game", "quality", "on_disk"):
            files_by_game.setdefault(game_id, []).append((quality, on_disk))
        renders = {
            game_id: render_counts(files) for game_id, files in files_by_game.items()
        }
        no_render = render_counts(())

        def link(name: str, pk: int) -> dict[str, str]:
            return {"href": reverse(name, args=[pk], request=request)}

        return Response(
            [
                {
                    "pk": game.pk,
                    "name": game.name,
                    "tournament": game.tournament.name,
                    "tournament_url": reverse(
                        "tournament-detail", args=[game.tournament_id], request=request
                    ),
                    "day_number": game.day_number,
                    "team1": game.team1.name if game.team1 else "",
                    "team2": game.team2.name if game.team2 else "",
                    "win_condition": game.win_condition,
                    "cuts": game.cut_count,
                    "ml_cuts": game.ml_cut_count,
                    "high_renders": renders.get(game.pk, no_render)["high"],
                    "youtube_render": renders.get(game.pk, no_render)["youtube"] > 0,
                    "renders": renders.get(game.pk, no_render),
                    "proxy": game.has_proxy,
                    "archive": game.has_archive,
                    "_links": {
                        "self": link("game-detail", game.pk),
                        "generate_proxy": link("game-generate-proxy", game.pk),
                        "create_archive": link("game-create-archive", game.pk),
                        "ml_cut": link("game-ml-cut", game.pk),
                        "clean_youtube_renders": link(
                            "game-clean-youtube-renders", game.pk
                        ),
                    },
                }
                for game in games
            ]
        )

    @action(detail=False, methods=[HTTPMethod.GET], url_path="storage")
    def storage(self, request: Request) -> Response:
        """Return what each game keeps on disk, keyed by game pk.

        Apart from the lists themselves: it reads the size of every file, a
        few seconds over every game when the drives are cold. `?tournament=`
        narrows it to one tournament's games.
        """
        from core.utils.storage import storage_by_game

        games = Game.objects.select_related("tournament")
        tournament = request.query_params.get("tournament")
        if tournament:
            games = games.filter(tournament_id=tournament)
        return Response(
            {str(pk): found.as_json() for pk, found in storage_by_game(games).items()}
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="files", url_name="files")
    def files_on_disk(self, request: Request, pk: str | None = None) -> Response:
        """List the game's rushes, archive, proxies and renders.

        From the recorded disk state, never the disk. Each file says whether
        it can be deleted now, and if not, why.
        """
        from core.utils.game_files import list_game_files

        _ = pk, request
        return Response(list_game_files(self.get_object()))

    @action(detail=True, methods=[HTTPMethod.POST], url_path="set-sources")
    def set_sources(self, request: Request, pk: str | None = None) -> Response:
        """Set the game's rushes, in order, from names of the rush folder."""
        from core.utils.game_files import FileActionError, set_sources

        _ = pk
        game = self.get_object()
        files = request.data.get("files")
        if not isinstance(files, list):
            return Response(
                {"detail": gettext("files must be a list.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            names = set_sources(game, [str(name) for name in files])
        except FileActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"files": names})

    def _delete_file(self, request: Request, kind: str) -> Response:
        """Delete one of the game's files of `kind`, named by `id` in the body."""
        from core.utils.game_files import (
            FileActionError,
            delete_rush,
            delete_video_file,
            list_game_files,
        )

        game = self.get_object()
        file_id = str(request.data.get("id") or "")
        if not file_id:
            return Response(
                {"detail": gettext("id is required.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            if kind == "rush":
                delete_rush(game, file_id)
            else:
                delete_video_file(game, kind, file_id)
        except FileActionError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except OSError as exc:
            return Response(
                {"detail": gettext("The disk refused: %(error)s") % {"error": exc}},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        game.refresh_from_db()
        return Response(list_game_files(game))

    # One action per kind: each will get its own permission once there are
    # users.
    @action(detail=True, methods=[HTTPMethod.POST], url_path="delete-rush")
    def delete_rush(self, request: Request, pk: str | None = None) -> Response:
        """Delete a rush from the disk; only once an archive stands for it."""
        _ = pk
        return self._delete_file(request, "rush")

    @action(detail=True, methods=[HTTPMethod.POST], url_path="delete-archive")
    def delete_archive(self, request: Request, pk: str | None = None) -> Response:
        """Delete the archive file; only while every rush is on disk."""
        _ = pk
        return self._delete_file(request, "archive")

    @action(detail=True, methods=[HTTPMethod.POST], url_path="delete-proxy")
    def delete_proxy(self, request: Request, pk: str | None = None) -> Response:
        """Delete a proxy file."""
        _ = pk
        return self._delete_file(request, "proxy")

    @action(detail=True, methods=[HTTPMethod.POST], url_path="delete-render")
    def delete_render(self, request: Request, pk: str | None = None) -> Response:
        """Delete a render file of one of the game's cuts."""
        _ = pk
        return self._delete_file(request, "render")

    @action(detail=True, methods=[HTTPMethod.POST], url_path="clean-youtube-renders")
    def clean_youtube_renders(
        self, request: Request, pk: str | None = None
    ) -> Response:
        """Delete the YouTube masters of this game that are already uploaded."""
        from core.utils.game_files import clean_youtube_renders

        _ = request, pk
        return Response(clean_youtube_renders(self.get_object()))

    @action(detail=True, methods=[HTTPMethod.GET], url_path="cuts")
    def cuts(self, request: Request, pk: str | None = None) -> Response:
        """Get the cuts associated with this game."""
        _ = pk, request
        game = self.get_object()
        qs = Cut.objects.filter(game=game).order_by("name")
        serializer = CutSerializer(qs, many=True, context=self.get_serializer_context())
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="generate_proxy")
    def generate_proxy(self, request: Request, pk: str | None = None) -> Response:
        """Generate the proxy video."""
        _ = pk
        game = self.get_object()
        preset = request.data.get("quality") or "low"

        try:
            item = game.enqueue_proxy_render(preset=preset)
        except ValueError as exc:
            return Response({"status": "failed", "error": str(exc)}, status=400)
        except Exception as exc:
            return Response({"status": "failed", "error": str(exc)}, status=500)

        serializer = RenderQueueItemSerializer(
            item, context=self.get_serializer_context()
        )
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="create-cut")
    def create_cut(self, request: Request, pk: str | None = None) -> Response:
        """Create a new cut for the game."""
        _ = pk
        game = self.get_object()
        name = request.data.get("name") or "New cut"
        slug = request.data.get("slug") or slugify(name)
        type_cut = request.data.get("type_cut") or "MAN"
        cut = Cut.objects.create(game=game, name=name, slug=slug, type_cut=type_cut)
        default_json = json.dumps({"points": [], "overlays": []})
        filename = f"cut_{cut.pk}_data.json"
        cut.json_file.save(
            filename, ContentFile(default_json.encode("utf-8")), save=True
        )
        serializer = CutSerializer(cut, context=self.get_serializer_context())
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="ml-cut")
    def ml_cut(self, request: Request, pk: str | None = None) -> Response:
        """Create a cut and queue the model that fills it.

        The cut is created empty and immediately: the front has something to
        open and to watch, and the queue item carries the progress. It is
        created with type ML so it never becomes training material — a
        corrected proposal must be saved under another type.
        """
        _ = pk
        game = self.get_object()
        name = request.data.get("name") or f"Proposition ML {game.name}"
        run_name = request.data.get("run") or ""

        cut = Cut.objects.create(
            game=game, name=name, slug=slugify(name), type_cut="ML"
        )
        cut.json_file.save(
            f"cut_{cut.pk}_data.json",
            ContentFile(json.dumps({"points": [], "overlays": []}).encode("utf-8")),
            save=True,
        )
        item = cut.enqueue_ml_generation(run_name=run_name)

        return Response(
            {
                "detail": gettext("The cut proposal was added to the render queue."),
                "cut": CutSerializer(cut, context=self.get_serializer_context()).data,
                "render_queue_item_id": item.id,
                "status": item.status,
                "run": item.effective_run,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path="create_archive")
    def create_archive(self, request: Request, pk: str | None = None) -> Response:
        """Create a render queue item that generates the game archive."""
        _ = pk
        game = self.get_object()

        preset = request.data.get("preset") or RenderQueueItemArchive.DEFAULT_PRESET
        force = bool(request.data.get("force", False))

        try:
            item = game.enqueue_archive_render(preset=preset, force=force)
        except RushesMissingError as exc:
            return Response(
                {"detail": exc.message, "rushes_on_disk": False},
                status=status.HTTP_409_CONFLICT,
            )
        except ArchiveAlreadyExistsError as exc:
            return Response(
                {
                    "detail": exc.message,
                    "archive_video_id": exc.archive_video_id,
                    # Forcing is only possible from the rushes: the caller
                    # offers it only when they are all there.
                    "rushes_on_disk": game.has_rushes_on_disk(),
                },
                status=status.HTTP_409_CONFLICT,
            )

        return Response(
            {
                "detail": gettext(
                    "The archive generation was added to the render queue."
                ),
                "render_queue_item_id": item.id,
                "status": item.status,
                "preset": item.preset,
            },
            status=status.HTTP_201_CREATED,
        )


class TeamViewSet(viewsets.ModelViewSet[Team]):
    """Team viewset."""

    serializer_class = TeamSerializer
    queryset = Team.objects.all()
    rights: ClassVar[dict[str, str]] = {
        "destroy": "delete_content",
    }


def _decoding_options(data: Any, proposed: Any = None) -> tuple[Any, bool]:
    """Build a decode spec from a request body, clamped to sane ranges.

    Every value is optional: what is not sent keeps the value the proposal
    was decoded with (`proposed`, the comment's `decode` block, tuned for its
    run), so a caller can nudge one threshold without restating the others.
    """
    from game_autoedit.eval.decode import DecodeSpec

    defaults = DecodeSpec.from_json(proposed)

    def number(key: str, fallback: float, low: float, high: float) -> float:
        try:
            value = float(data.get(key, fallback))
        except (TypeError, ValueError):
            return fallback
        return max(low, min(high, value))

    spec = DecodeSpec(
        threshold={
            "in": number("threshold_in", defaults.threshold["in"], 0.0, 1.0),
            "out": number("threshold_out", defaults.threshold["out"], 0.0, 1.0),
        },
        min_peak_distance=number(
            "min_peak_distance", defaults.min_peak_distance, 0.0, 60.0
        ),
        min_gap=number("min_gap", defaults.min_gap, 0.0, 600.0),
        min_duration=number("min_duration", defaults.min_duration, 0.0, 600.0),
        max_duration=number("max_duration", defaults.max_duration, 1.0, 3600.0),
        inside_veto=number("inside_veto", defaults.inside_veto, 0.0, 1.0),
        snap_fraction=number("snap_fraction", defaults.snap_fraction, 0.0, 1.0),
        inside_weight=number("inside_weight", defaults.inside_weight, 0.0, 1.0),
        inside_smoothing=number(
            "inside_smoothing", defaults.inside_smoothing, 0.0, 10.0
        ),
    )
    snap = str(data.get("snap", "true")).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
    return spec, snap


class CutViewSet(viewsets.ModelViewSet[Cut]):
    """Cut viewset."""

    serializer_class = CutSerializer
    queryset = Cut.objects.all()
    rights: ClassVar[dict[str, str]] = {
        "destroy": "delete_content",
        "render": "run_render",
        "redecode": "run_render",
    }

    @action(detail=True, methods=[HTTPMethod.POST], url_path="render")
    def render(self, request: Request, pk: str | None = None) -> Response:
        """Render the cut immediately or enqueue it.

        With `youtube`, a YouTube master is rendered next to the preset asked
        (a `high` one, say). With `upload` (`{"channel": pk, "privacy":
        "private"}`) the master is uploaded once rendered: it takes the right
        to upload, and the metadata of the cut's video.
        """
        _ = pk
        cut = self.get_object()
        preset = request.data.get("preset") or "medium"
        to_queue = _truthy(request.data.get("to_queue"))
        upload = request.data.get("upload")
        # A YouTube master next to the render asked: the one that is uploaded.
        with_master = (
            preset != YOUTUBE_PRESET and _truthy(request.data.get("youtube"))
        ) or preset == YOUTUBE_PRESET
        target: tuple[VideoMetadata | None, YTChannel, str] | None = None
        if upload:
            checked = self._check_upload_after(
                request, cut, upload, with_master=with_master
            )
            if isinstance(checked, Response):
                return checked
            target = checked

        try:
            item = cut.enqueue_cut_render(preset=preset, run_now=not to_queue)
            master = item
            if with_master and preset != YOUTUBE_PRESET:
                master = cut.enqueue_cut_render(
                    preset=YOUTUBE_PRESET, run_now=not to_queue
                )
        except Exception as exc:
            return Response({"status": "failed", "error": str(exc)}, status=500)
        data = dict(
            RenderQueueItemSerializer(item, context=self.get_serializer_context()).data
        )
        if master is not item:
            data["master_job"] = master.pk
        if target is not None:
            metadata, channel, privacy = target
            job = queue_upload(
                metadata, channel, privacy, cut=cut, waits_for=master, confirm=True
            )
            data["upload_job"] = job.pk
        return Response(data)

    @staticmethod
    def _check_upload_after(
        request: Request, cut: Cut, upload: Any, *, with_master: bool
    ) -> tuple[VideoMetadata | None, YTChannel, str] | Response:
        """Check the upload asked with a render before anything is queued."""
        if not with_master or not isinstance(upload, dict):
            return Response(
                {
                    "detail": gettext("Only the YouTube master is uploaded."),
                    "code": "preset",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not request.user.has_perm(perm_name("youtube_upload")):
            return Response(
                {"detail": gettext("You may not upload to YouTube.")},
                status=status.HTTP_403_FORBIDDEN,
            )
        cut.ensure_video()
        # The game's metadata, if made: otherwise it is made once the render
        # is done, as "Sync videos" does.
        metadata = (
            cut.game.video_metadata
            or VideoMetadata.objects.filter(video=cut.rendered_video).first()
        )
        parsed = _upload_request(cast("Request", _Body(request, upload)))
        if isinstance(parsed, Response):
            return parsed
        channel, privacy, confirm = parsed
        try:
            check_upload(
                metadata, privacy, cut=cut, render_pending=True, confirm=confirm
            )
        except UploadRefusedError as exc:
            return _upload_refused(exc)
        return metadata, channel, privacy

    @action(detail=True, methods=[HTTPMethod.POST], url_path="redecode")
    def redecode(self, request: Request, pk: str | None = None) -> Response:
        """Re-derive the cut from its stored curves, with other thresholds.

        Costs a pass of numpy over a file already on disk — no model, no GPU —
        so a person can turn a threshold and watch the result.

        Nothing is written unless `apply` is true: a proposal that has already
        been corrected by hand would otherwise be silently overwritten by a
        slider.
        """
        _ = pk
        cut = self.get_object()
        if not cut.has_curves:
            return Response(
                {"detail": gettext("This cut carries no curves.")},
                status=status.HTTP_404_NOT_FOUND,
            )

        previous = cut.get_json()
        comment = previous.get("comment", {})
        spec, snap = _decoding_options(request.data, comment.get("decode"))
        fps = comment.get("fps") or DEFAULT_FPS
        apply_changes = str(request.data.get("apply", "")).strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

        cache = settings.AUTOEDIT_CACHE
        try:
            decoding = redecode_cut(
                Path(cut.curves_file.path),
                fps=float(fps),
                game_id=cut.game_id,
                decode_spec=spec,
                paths=Paths(root=Path(cache)) if cache else None,
                snap=snap,
                previous=previous,
            )
        except UnusableGameError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        if apply_changes:
            cut.set_json(decoding.payload)

        return Response(
            {
                "applied": apply_changes,
                "snapped": decoding.snapped,
                "segments": decoding.segments,
                "points": decoding.payload["points"],
                "stats": decoding.payload["comment"]["stats"],
                "review": decoding.payload["comment"]["review"],
                # What the side classifier makes of these very segments, when
                # the run carries one: re-derived here, never stale.
                "sides": decoding.payload["comment"].get("sides", []),
            }
        )

    @action(detail=True, methods=[HTTPMethod.GET], url_path="curves")
    def curves(self, request: Request, pk: str | None = None) -> Response:
        """Return the model's probability curves, thinned for display.

        `points` says how many values per channel to return; the default is
        wide enough for any timeline. Thresholds come along so the front can
        draw the line a peak had to clear to become a boundary.
        """
        _ = pk
        cut = self.get_object()
        if not cut.has_curves:
            return Response(
                {"detail": gettext("This cut carries no curves.")},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            points = int(request.query_params.get("points", DEFAULT_POINTS))
        except (TypeError, ValueError):
            points = DEFAULT_POINTS

        try:
            curves = load_curves(Path(cut.curves_file.path), points=points)
        except CurvesUnreadableError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        comment = cut.get_json().get("comment", {})
        return Response(
            {
                **curves.payload(),
                "fps": comment.get("fps"),
                "decode": comment.get("decode", {}),
                "run": comment.get("model", {}).get("run"),
            }
        )

    @action(detail=True, methods=[HTTPMethod.POST], url_path="gen-from-file")
    def gen_from_file(self, request: Request, pk: str | None = None) -> Response:
        """Generate cut JSON payload from an XML file."""
        _ = pk
        cut = self.get_object()
        upload_file = request.FILES.get("upload_file")
        if not upload_file:
            return Response(
                {"status": "failed", "error": gettext("upload_file is required.")},
                status=400,
            )
        if upload_file.name.split(".")[-1] not in ["otio", "json"]:
            return Response(
                {
                    "status": "failed",
                    "error": gettext(
                        "The uploaded file is '%(extension)s', expected 'otio' "
                        "or 'json'."
                    )
                    % {"extension": upload_file.name.split(".")[-1]},
                },
                status=400,
            )
        try:
            payload = cut.gen_from_file(upload_file.read())
            cut.set_json(payload)
        except ElementTree.ParseError as exc:
            return Response({"status": "failed", "error": str(exc)}, status=400)
        except Exception as exc:
            return Response({"status": "failed", "error": str(exc)}, status=500)

        serializer = CutSerializer(cut, context=self.get_serializer_context())
        return Response(serializer.data)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="gen-from-rendered")
    def gen_from_rendered(self, request: Request, pk: str | None = None) -> Response:
        """Generate cut JSON payload from a rendered video path or filename."""
        _ = pk
        cut = self.get_object()
        raw_path = request.data.get("path") or request.data.get("filename")
        if not raw_path:
            return Response(
                {"status": "failed", "error": gettext("path or filename is required.")},
                status=400,
            )

        if not cut.game or not cut.game.tournament:
            return Response(
                {
                    "status": "failed",
                    "error": gettext("The cut has no tournament."),
                },
                status=400,
            )

        candidate = Path(str(raw_path)).expanduser()
        rendered_dir = cut.game.tournament.get_rendered_path().absolute()
        if request.data.get("filename"):
            candidate = rendered_dir / Path(str(raw_path)).name
        elif not candidate.is_absolute():
            candidate = rendered_dir / candidate
        if not candidate.exists():
            return Response(
                {
                    "status": "failed",
                    "error": gettext("File not found: %(path)s") % {"path": candidate},
                },
                status=404,
            )

        try:
            payload = cut.enqueue_cut_times_generation(candidate)
        except Exception as exc:
            return Response({"status": "failed", "error": str(exc)}, status=500)
        serializer = RenderQueueItemSerializer(
            payload, context=self.get_serializer_context()
        )
        return Response(serializer.data)

    @action(detail=False, methods=[HTTPMethod.GET], url_path="cut-types")
    def cut_types(self, request: Request) -> Response:
        """Return available cut templates."""
        _ = request
        return Response(
            [{"code": code, "label": label} for code, label in Cut.CUT_TYPES]
        )


class RenderQueueItemViewSet(viewsets.ModelViewSet[RenderQueueItem]):
    """Render queue viewset."""

    serializer_class = RenderQueueItemSerializer
    #: Every way a job reaches its cut and its game, read with the jobs: the
    #: list names them on every row.
    queryset = RenderQueueItem.objects.select_related(
        "renderqueueitemffmpeg__renderqueueitemcut__cut__game",
        "renderqueueitemffmpeg__renderqueueitemproxy__game",
        "renderqueueitemffmpeg__renderqueueitemarchive__game",
        "renderqueueitemgencut__cut__game",
        "renderqueueitemmlcut__cut__game",
    ).order_by("created_at")
    rights: ClassVar[dict[str, str]] = {
        "run": "run_render",
        "reset": "run_render",
        "destroy": "run_render",
    }

    http_method_names = ("get", "head", "options", "post", "patch", "delete")

    @action(detail=True, methods=[HTTPMethod.POST], url_path="run")
    def run(self, request: Request, pk: str | None = None) -> Response:
        """Run a queued render job immediately."""
        _ = request, pk
        item = self.get_object()
        try:
            # Ahead of the queue: the worker takes it as soon as it is free.
            item.run_now()
        except ValueError:
            return Response({"status": "running"}, status=409)
        except Exception as exc:
            return Response({"status": "failed", "error": str(exc)}, status=500)
        serializer = RenderQueueItemSerializer(
            item, context=self.get_serializer_context()
        )
        return Response(serializer.data)

    @action(detail=False, methods=[HTTPMethod.GET], url_path="counts")
    def counts(self, request: Request) -> Response:
        """Return the number of jobs in each status, for the navigation badge."""
        _ = request
        return Response(
            dict(
                RenderQueueItem.objects.order_by()
                .values_list("status")
                .annotate(total=Count("pk"))
            )
        )

    @action(detail=False, methods=[HTTPMethod.GET], url_path="forecast")
    def forecast(self, request: Request) -> Response:
        """Return how long each unfinished job should take, in worker order.

        Apart from the list: it may have to probe new footage, and the list
        must not wait on that.
        """
        _ = request
        from core.utils.render_forecast import forecast

        return Response(forecast())

    @action(detail=True, methods=[HTTPMethod.POST], url_path="reset")
    def reset(self, request: Request, pk: str | None = None) -> Response:
        """Reset a render queue item to pending.

        A running job is stopped by its worker, maybe on another machine: the
        answer waits a few seconds for it, then tells where the job stands.
        """
        _ = request, pk
        item = self.get_object()
        item.reset()
        deadline = time.monotonic() + RESET_WAIT_SECONDS
        while item.cancel_requested and time.monotonic() < deadline:
            time.sleep(0.25)
            item.refresh_from_db()
        serializer = RenderQueueItemSerializer(
            item, context=self.get_serializer_context()
        )
        return Response(serializer.data)


class VideoViewSet(viewsets.ReadOnlyModelViewSet[Video]):
    """Read-only ViewSet for videos."""

    queryset = (
        Video.objects.select_related("game", "cut", "cut__game")
        .prefetch_related("files")
        .all()
    )
    serializer_class = VideoSerializer
    pagination_class = StandardResultsSetPagination

    @action(detail=True, methods=["get"], url_path="files")
    def files(self, request: Request, pk: str | None = None) -> Response:
        """Return the files for one video."""
        _ = pk
        video = self.get_object()
        serializer = VideoSerializer(
            video.files.all(), many=True, context={"request": request}
        )
        return Response(serializer.data)


class SplitPreviewViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet[SplitPreview],
):
    """The games a take's pictures show, asked before anything is made.

    `POST {"samples": n}` opens a preview of a take sampled `n` times; its
    pictures follow by batches (`frames`), then `finish` puts it in the
    analysis lane; a `GET` tells where it stands and, once done, its games.
    """

    serializer_class = SplitPreviewSerializer
    queryset = SplitPreview.objects.all()

    @action(detail=True, methods=[HTTPMethod.POST], url_path="frames")
    def frames(self, request: Request, pk: str | None = None) -> Response:
        """Keep a batch of pictures: `rows` (JSON list), then `frames`, two a row."""
        from core.utils.split_preview import PreviewError, save_frames

        _ = pk
        preview = self.get_object()
        try:
            rows = [int(row) for row in json.loads(request.data.get("rows", "[]"))]
            held = save_frames(preview, rows, request.FILES.getlist("frames"))
        except (PreviewError, TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"held": held})

    @action(detail=True, methods=[HTTPMethod.POST], url_path="runs")
    def runs(self, request: Request, pk: str | None = None) -> Response:
        """Keep a batch of runs: `meta` (JSON) and `data`, the frames' bytes."""
        from core.utils.split_preview import PreviewError, save_runs

        _ = pk
        preview = self.get_object()
        data = request.FILES.get("data")
        if data is None:
            return Response(
                {"detail": gettext("No bytes.")}, status=status.HTTP_400_BAD_REQUEST
            )
        try:
            held = save_runs(preview, json.loads(request.data.get("meta", "")), data)
        except (PreviewError, TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"held": held})

    @action(detail=True, methods=[HTTPMethod.POST], url_path="attach")
    def attach(self, request: Request, pk: str | None = None) -> Response:
        """Give a take of a card sent already its games from this preview.

        `{"take": pk}`: for a take whose files are not on the server, the
        page reads its pictures again and sends them as a preview.
        """
        from core.models.card import CardTake
        from core.utils.split_preview import attach

        _ = pk
        preview = self.get_object()
        take = _first_with_pk(CardTake.objects, request.data.get("take"))
        if take is None:
            return Response(
                {"detail": gettext("Unknown take.")}, status=status.HTTP_400_BAD_REQUEST
            )
        attach(preview, take)
        preview.refresh_from_db()
        return Response(self.get_serializer(preview).data)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="finish")
    def finish(self, request: Request, pk: str | None = None) -> Response:
        """Every picture is sent: analyse them."""
        from core.utils.split_preview import finish

        _ = pk, request
        preview = self.get_object()
        finish(preview)
        preview.refresh_from_db()
        return Response(self.get_serializer(preview).data)


class CardImportViewSet(viewsets.ModelViewSet[CardImport]):
    """The SD cards unloaded into a tournament: `?tournament=` narrows it.

    Creating a card records it and its takes, and gives each file its name
    in the card's folder of the rushes; the files are then sent one by one
    with the tournament's `upload-rush`. Deleting a card forgets the record,
    never a file.
    """

    serializer_class = CardImportSerializer
    rights: ClassVar[dict[str, str]] = {
        "destroy": "delete_content",
        "analyse": "run_ml_cut",
    }

    def get_queryset(self) -> Any:
        """Return the cards, of one tournament when asked."""
        cards = CardImport.objects.select_related("tournament").prefetch_related(
            "takes__analysis", "takes__proposals"
        )
        tournament = self.request.query_params.get("tournament")
        if tournament:
            cards = cards.filter(tournament_id=tournament)
        return cards

    @action(detail=False, methods=[HTTPMethod.GET], url_path="disk")
    def disk(self, request: Request) -> Response:
        """The takes of a tournament's rush folder that no card holds yet.

        `?tournament=` names it. Reads the files the database does not know.
        """
        from core.utils.disk_rushes import find_takes

        tournament = _first_with_pk(
            Tournament.objects, request.query_params.get("tournament")
        )
        if tournament is None:
            return Response(
                {"detail": gettext("Unknown tournament.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response([take.as_dict() for take in find_takes(tournament)])

    @action(detail=False, methods=[HTTPMethod.POST], url_path="disk-import")
    def disk_import(self, request: Request) -> Response:
        """Make a card of rushes already in the folder; its games are analysed.

        The body is `{"tournament", "name", "field_number", "takes": [{"files",
        "day_number", "field_number"}]}`.
        """
        from core.utils.disk_rushes import DiskImportError, import_takes

        tournament = _first_with_pk(Tournament.objects, request.data.get("tournament"))
        if tournament is None:
            return Response(
                {"detail": gettext("Unknown tournament.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            card = import_takes(
                tournament,
                list(request.data.get("takes") or []),
                name=str(request.data.get("name") or ""),
                field_number=int(request.data.get("field_number") or 0),
            )
        except (DiskImportError, TypeError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(card).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=[HTTPMethod.POST], url_path="analyse")
    def analyse(self, request: Request, pk: str | None = None) -> Response:
        """Analyse again the card's takes whose files are all in place."""
        from core.utils.analysis_lane import requeue

        _ = pk, request
        card = self.get_object()
        queued, without_files = requeue(card.pk)
        return Response({"queued": queued, "without_files": without_files})

    @action(detail=True, methods=[HTTPMethod.POST], url_path="create-games")
    def create_games(self, request: Request, pk: str | None = None) -> Response:
        """Make the validated games of the card, and queue their proxy and archive.

        The body is `{"games": [...]}`, each a span of a take (`take`,
        `start`, `end`, in seconds on the take) with its number, teams and
        condition. All or nothing.
        """
        from core.utils.card_games import CardGameError, create_games, parse_requests

        _ = pk
        card = self.get_object()
        try:
            games = create_games(card, parse_requests(request.data.get("games")))
        except (CardGameError, ValueError) as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            GameSerializer(
                games, many=True, context=self.get_serializer_context()
            ).data,
            status=status.HTTP_201_CREATED,
        )
