"""YouTube upload queue item: sends a finished render to a channel."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import models

from core.models.render_queue.base import RenderQueueItemBase

if TYPE_CHECKING:
    from pathlib import Path

    from core.models.media import VideoMetadata


class RenderQueueItemYouTubeUpload(RenderQueueItemBase):
    """Queue item that uploads the render of a VideoMetadata to a channel.

    The title is the metadata's internal name and the description its own, read
    when the job runs.
    The video is never published by it: `privacy` is private or unlisted. Done,
    the YouTube video is recorded and linked to the metadata, so the thumbnail
    and the description are then updated as for any other video.
    """

    class Privacy(models.TextChoices):
        """What the video is on YouTube once uploaded."""

        PRIVATE = "private", "private"
        UNLISTED = "unlisted", "unlisted"

    #: What is uploaded. Empty while the render it waits for is not made: the
    #: metadata is then made from the cut's game when the job runs.
    video_metadata = models.ForeignKey(
        "core.VideoMetadata",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="uploads",
    )
    #: The cut whose render is uploaded, when the metadata is yet to be made.
    cut = models.ForeignKey(
        "core.Cut",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="uploads",
    )
    channel = models.ForeignKey(
        "core.YTChannel", on_delete=models.PROTECT, related_name="uploads"
    )
    privacy = models.CharField(
        max_length=10, choices=Privacy.choices, default=Privacy.PRIVATE
    )
    #: The video YouTube made: set once the upload is done.
    yt_video = models.ForeignKey(
        "core.YTVideo",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        """Model metadata."""

        db_table = "game_edit_render_queue_upload"

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Ensure the job type matches uploads."""
        self.job_type = self.JobType.UPLOAD
        super().save(*args, **kwargs)

    @property
    def metadata(self) -> str:
        """Return what is uploaded, and where."""
        metadata = self.video_metadata
        title = (
            metadata.upload_title
            if metadata is not None
            else (self.cut.name if self.cut is not None else "")
        )
        return f"{title} → {self.channel.name} ({self.privacy})"

    def ensure_metadata(self) -> VideoMetadata:
        """Return the metadata, made from the cut's game when it is not yet.

        Raises:
            RuntimeError: it cannot be made (no teams, no render).
        """
        if self.video_metadata is not None:
            return self.video_metadata
        from core.utils.game_metadata import ensure_game_metadata

        if self.cut is None:
            raise RuntimeError("This upload has neither metadata nor cut.")
        _, metadata, reason = ensure_game_metadata(self.cut.game)
        if metadata is None:
            raise RuntimeError(f"The YouTube metadata cannot be made: {reason}.")
        self.video_metadata = metadata
        self.save(update_fields=["video_metadata"])
        return metadata

    def source_path(self) -> Path:
        """Return the file to upload: the YouTube render, else a high one.

        Raises:
            RuntimeError: the metadata has no such render on disk.
        """
        video = self.ensure_metadata().video
        video_file = video.publishable_file() if video is not None else None
        if video_file is None:
            raise RuntimeError("No YouTube or high render on disk to upload.")
        return video_file.real_path

    def _execute(self) -> None:
        """Upload the render, then record and link the video YouTube made.

        Run again after a success, it does nothing: the video is recorded.

        Raises:
            RuntimeError: nothing to upload, or the day's uploads are used.
        """
        from core.models.media import YTVideo

        if self.yt_video_id is not None:
            return
        key = self.channel.key()
        if key.uploads_today() >= key.daily_uploads:
            raise RuntimeError(
                f"The {key.daily_uploads} uploads of the day are used on the "
                f"key {key.name}: try again after midnight, Pacific time."
            )
        metadata = self.ensure_metadata()
        # Read again: it may have changed since the upload was asked for.
        title = metadata.upload_title
        if not title:
            raise RuntimeError(
                "The video has no name: name it, then ask for the upload again."
            )
        path = self.source_path()
        interaction = self.channel.interaction()
        with self.timed("upload"):
            uploaded = interaction.upload_video(
                path,
                title=title,
                description=metadata.description,
                privacy=self.privacy,
            )
        video, _ = YTVideo.objects.get_or_create(
            video_id=uploaded.video_id, defaults={"channel": self.channel}
        )
        video.channel = self.channel
        video.store(uploaded)
        video.save()
        video.link_to(metadata)
        self.yt_video = video
        self.save(update_fields=["yt_video"])
