"""Asking for an upload of a render to YouTube: what is checked, what is queued."""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.models.render_queue.base import RenderQueueItemBase
from core.models.render_queue.upload import RenderQueueItemYouTubeUpload

if TYPE_CHECKING:
    from core.models.cut import Cut
    from core.models.media import VideoMetadata, YTChannel

Status = RenderQueueItemBase.Status


class UploadRefusedError(Exception):
    """The upload cannot be asked for; `code` tells why, for the front."""

    def __init__(self, code: str, message: str) -> None:
        """Keep the reason with its message."""
        super().__init__(message)
        self.code = code


def check_upload(
    metadata: VideoMetadata | None,
    privacy: str,
    *,
    cut: Cut | None = None,
    render_pending: bool = False,
    confirm: bool = False,
) -> None:
    """Refuse an upload that would fail, or be a second one by mistake.

    `metadata` is None when the render is to be made first: the metadata is
    then made from the game of `cut`, which needs its teams. `render_pending`:
    the render is still to be made, so it cannot be looked for on the disk
    yet. `confirm`: send it again though a video of it is already on YouTube.

    Raises:
        UploadRefusedError: with a `code` of `privacy`, `title`, `no_teams`,
            `no_render`, `already_queued` or `already_uploaded`.
    """
    if privacy not in tuple(RenderQueueItemYouTubeUpload.Privacy):
        raise UploadRefusedError(
            "privacy", "The video is uploaded private or unlisted."
        )
    pending = RenderQueueItemYouTubeUpload.objects.filter(
        status__in=(Status.CREATED, Status.WAITING, Status.RUNNING)
    )
    if metadata is None:
        game = cut.game if cut is not None else None
        if (
            game is None
            or game.tournament is None
            or game.team1 is None
            or game.team2 is None
        ):
            raise UploadRefusedError(
                "no_teams",
                "The game needs its tournament and its two teams to name the video.",
            )
        pending = pending.filter(cut=cut)
    else:
        if not metadata.upload_title:
            raise UploadRefusedError("title", "The video has no name.")
        if not render_pending and (
            metadata.video is None or metadata.video.publishable_file() is None
        ):
            raise UploadRefusedError(
                "no_render", "There is no YouTube or high render on disk to upload."
            )
        pending = pending.filter(video_metadata=metadata)
    if pending.exists():
        raise UploadRefusedError(
            "already_queued", "An upload of this video is already queued."
        )
    if not confirm and metadata is not None and metadata.linked_yt_videos.exists():
        raise UploadRefusedError(
            "already_uploaded", "This video already has a video on YouTube."
        )


def queue_upload(
    metadata: VideoMetadata | None,
    channel: YTChannel,
    privacy: str,
    *,
    cut: Cut | None = None,
    waits_for: RenderQueueItemBase | None = None,
    confirm: bool = False,
) -> RenderQueueItemYouTubeUpload:
    """Queue the upload of the render of `metadata` to `channel`.

    With `waits_for`, the upload is taken once that job (the render) is done.
    Without metadata yet, `cut` says which render is uploaded.

    Raises:
        UploadRefusedError: see `check_upload`.
    """
    check_upload(
        metadata,
        privacy,
        cut=cut,
        render_pending=waits_for is not None,
        confirm=confirm,
    )
    return RenderQueueItemYouTubeUpload.objects.create(
        video_metadata=metadata,
        cut=cut if metadata is None else None,
        channel=channel,
        privacy=privacy,
        waits_for=waits_for,
        status=Status.WAITING,
    )
