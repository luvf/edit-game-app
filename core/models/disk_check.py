"""The log of the checks that bring the recorded disk state up to date."""

from __future__ import annotations

from typing import Any, ClassVar, cast

from django.db import models
from django.utils.translation import gettext_lazy


class DiskCheck(models.Model):
    """One pass over every video file, comparing the database with the disk.

    The pages read `VideoFile.on_disk` instead of the disk. A pass sets it
    right for whatever changed behind the app's back: a file deleted or
    moved by hand, a drive swapped. See `core.utils.disk_check`.
    """

    class Trigger(models.TextChoices):
        """What started the pass."""

        STARTUP = "startup", gettext_lazy("server start")
        #: Before the passes were weekly.
        DAILY = "daily", gettext_lazy("daily")
        WEEKLY = "weekly", gettext_lazy("weekly")
        COMMAND = "command", gettext_lazy("command")

    trigger = models.CharField(max_length=10, choices=Trigger.choices)
    #: The server launch that ran a startup pass.
    server = models.CharField(max_length=40, blank=True, default="")
    started_at = models.DateTimeField()
    finished_at = models.DateTimeField(null=True, blank=True)
    checked = models.PositiveIntegerField(default=0)
    present = models.PositiveIntegerField(default=0)
    missing = models.PositiveIntegerField(default=0)
    #: Files recorded absent and found, and the reverse.
    appeared = models.PositiveIntegerField(default=0)
    disappeared = models.PositiveIntegerField(default=0)
    #: Files left as they were: their drive did not answer.
    skipped = models.PositiveIntegerField(default=0)
    #: Tournament folders walked, and the files found in them.
    folders = models.PositiveIntegerField(default=0)
    folder_files = models.PositiveIntegerField(default=0)
    unreachable = models.TextField(
        blank=True, default="", help_text=gettext_lazy("the roots that did not answer")
    )
    error = models.TextField(blank=True, default="")

    class Meta:
        """Model metadata."""

        db_table = "game_edit_disk_check"
        ordering: ClassVar[list[str]] = ["-started_at", "-pk"]

    def __str__(self) -> str:
        """To string representation."""
        return f"{self.get_trigger_display()} {self.started_at:%Y-%m-%d %H:%M}"


class TournamentFile(models.Model):
    """A file of a tournament's folder, as the last disk check found it.

    The room a tournament or a game takes is added up from these, not from
    the disk: the rushes are nowhere else in the database, and reading the
    size of every file of every folder on the NAS took seconds per page.

    A rush also carries what it is (see `core.utils.rush_fingerprint`): a
    fingerprint that tells two copies of one file apart from two takes, and
    what ffprobe reads in it. Both are read once, from 2 MB of the file and
    its index; a file whose size changes is read again.
    """

    tournament = models.ForeignKey(
        "core.Tournament", on_delete=models.CASCADE, related_name="folder_files"
    )
    path = models.CharField(max_length=1024, unique=True)
    size = models.PositiveBigIntegerField()
    seen_at = models.DateTimeField()

    # The fingerprint. The first MB is picture only; the last holds the
    # index (`moov`), with the dates and the size of every frame: two
    # independent checks. The full hash is only worked out when needed, to
    # settle a duplicate, or for free while an upload is copied.
    head_sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    tail_sha256 = models.CharField(max_length=64, blank=True, default="", db_index=True)
    full_sha256 = models.CharField(max_length=64, blank=True, default="")
    fingerprinted_at = models.DateTimeField(null=True, blank=True)

    # What ffprobe reads, from the index at the end of the file.
    duration = models.FloatField(null=True, blank=True)
    frames = models.PositiveIntegerField(null=True, blank=True)
    video_codec = models.CharField(max_length=20, blank=True, default="")
    width = models.PositiveSmallIntegerField(null=True, blank=True)
    height = models.PositiveSmallIntegerField(null=True, blank=True)
    #: As ffprobe gives it, `60000/1001`: exact, unlike its value.
    frame_rate = models.CharField(max_length=20, blank=True, default="")
    video_bitrate = models.PositiveIntegerField(null=True, blank=True)
    audio_codec = models.CharField(max_length=20, blank=True, default="")
    audio_rate = models.PositiveIntegerField(null=True, blank=True)
    audio_channels = models.PositiveSmallIntegerField(null=True, blank=True)
    #: When the take began, by the camera's clock: shared by every chapter
    #: of a take. The clock is local time, though tagged UTC, and can be
    #: plain wrong (a camera reset to 2021).
    recorded_at = models.DateTimeField(null=True, blank=True)
    #: When the chapter began, by the timecode track: `HH:MM:SS:FF`.
    timecode = models.CharField(max_length=20, blank=True, default="")
    firmware = models.CharField(max_length=40, blank=True, default="")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    #: The take and chapter, read from a GoPro name.
    take = models.PositiveIntegerField(null=True, blank=True)
    chapter = models.CharField(max_length=4, blank=True, default="")
    #: What rarely changes, in one line: pixel format, colours, tracks.
    media_summary = models.CharField(max_length=200, blank=True, default="")
    probed_at = models.DateTimeField(null=True, blank=True)
    #: Why the last look failed, if it did.
    describe_error = models.CharField(max_length=300, blank=True, default="")

    #: Everything worked out from the content: forgotten when the size changes.
    DESCRIPTION_FIELDS = (
        "head_sha256",
        "tail_sha256",
        "full_sha256",
        "fingerprinted_at",
        "duration",
        "frames",
        "video_codec",
        "width",
        "height",
        "frame_rate",
        "video_bitrate",
        "audio_codec",
        "audio_rate",
        "audio_channels",
        "recorded_at",
        "timecode",
        "firmware",
        "latitude",
        "longitude",
        "take",
        "chapter",
        "media_summary",
        "probed_at",
        "describe_error",
    )

    class Meta:
        """Model metadata."""

        db_table = "game_edit_tournament_file"

    def __str__(self) -> str:
        """To string representation."""
        return self.path

    @classmethod
    def description_defaults(cls) -> dict[str, Any]:
        """Return the empty value of every field read from the content."""
        return {
            name: cast(
                "models.Field[Any, Any]", cls._meta.get_field(name)
            ).get_default()
            for name in cls.DESCRIPTION_FIELDS
        }

    def forget_description(self) -> None:
        """Clear what was read from the content. Does not save."""
        for name, value in self.description_defaults().items():
            setattr(self, name, value)


class RushUpload(models.Model):
    """A rush sent from a browser, from its first chunk to its place.

    The chunks land on the local disk, which is fast; once all are there,
    the file is copied to the tournament's rush folder, mostly on the NAS,
    behind the user's back. The row says where it is, so that a server
    restart resumes the copy instead of losing it.
    """

    class Status(models.TextChoices):
        """Where the upload stands."""

        RECEIVING = "receiving", gettext_lazy("receiving")
        RECEIVED = "received", gettext_lazy("received, waiting for the copy")
        TRANSFERRING = "transferring", gettext_lazy("copying")
        DONE = "done", gettext_lazy("in place")
        FAILED = "failed", gettext_lazy("failed")

    tournament = models.ForeignKey(
        "core.Tournament", on_delete=models.CASCADE, related_name="rush_uploads"
    )
    name = models.CharField(max_length=200)
    size = models.PositiveBigIntegerField()
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.RECEIVING
    )
    staging_path = models.CharField(max_length=1024)
    head_sha256 = models.CharField(max_length=64, blank=True, default="")
    tail_sha256 = models.CharField(max_length=64, blank=True, default="")
    full_sha256 = models.CharField(max_length=64, blank=True, default="")
    duration = models.FloatField(null=True, blank=True)
    error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    #: The uploads not yet in place: their rush is coming.
    PENDING = (Status.RECEIVING, Status.RECEIVED, Status.TRANSFERRING)

    class Meta:
        """Model metadata."""

        db_table = "game_edit_rush_upload"
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["tournament", "name"],
                condition=models.Q(
                    status__in=["receiving", "received", "transferring"]
                ),
                name="rush_upload_one_pending_per_name",
            )
        ]

    def __str__(self) -> str:
        """To string representation."""
        return f"{self.name} ({self.get_status_display()})"
