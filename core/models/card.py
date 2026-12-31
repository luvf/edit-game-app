"""An SD card unloaded whole into a tournament, and the takes it held."""

from __future__ import annotations

import re
import uuid
from typing import ClassVar

from django.db import models
from django.utils.text import slugify
from django.utils.translation import gettext_lazy


def folder_of(name: str) -> str:
    """Return the folder a card's name makes: slugged, spaces as underscores."""
    return slugify(re.sub(r"\s+", "_", name.strip()))[:70]


class CardImport(models.Model):
    """One camera's card, sent whole into a tournament's rush folder.

    A card given a name puts its files in a sub-folder of its own,
    `rushs/<folder>/<name>`, so that two cameras numbering their takes alike
    never meet; one left without a name puts them in `rushs/` itself, under
    their names (`folder` empty). A few cards sent on 2026-11-25 had them
    renamed `rushs/<folder>_<name>` instead (`renamed`). The card says which field
    it filmed — for all its takes, or take by take — and how far its clock
    was off: the takes are put on the tournament's days from it.
    """

    tournament = models.ForeignKey(
        "core.Tournament", on_delete=models.CASCADE, related_name="cards"
    )

    class Source(models.TextChoices):
        """Where the card's files came from."""

        #: Sent from the page, chosen on a PC.
        CARD = "card", gettext_lazy("card sent")
        #: Put in the rush folder by hand, imported as they are.
        DISK = "disk", gettext_lazy("already on disk")

    #: Empty: the card has no name, its files go to `rushs/` itself.
    name = models.CharField(max_length=100, blank=True, default="")
    #: The card's name in the rushes: its sub-folder, or its files' prefix;
    #: empty when it has no name.
    folder = models.SlugField(max_length=80, blank=True, default="")
    #: Its files are renamed `<folder>_<name>` in the rush folder itself,
    #: rather than put in a sub-folder.
    renamed = models.BooleanField(default=False)
    #: The proxy its games get once their rushes are in place; empty: none.
    proxy_preset = models.CharField(
        max_length=12,
        blank=True,
        default="low_lrv",
        choices=[
            ("low_lrv", gettext_lazy("low, from the .LRV")),
            ("low", "low"),
            ("medium", "medium"),
            ("high", "high"),
            ("", gettext_lazy("none")),
        ],
    )
    #: Where its files came from: sent, or already in the folder.
    source = models.CharField(max_length=8, choices=Source.choices, default=Source.CARD)
    #: The field the card filmed, unless the takes say otherwise.
    field_number = models.PositiveSmallIntegerField(default=0)
    #: The field is chosen take by take: a camera moved during the event.
    fields_per_take = models.BooleanField(default=False)
    #: Seconds to add to the camera's clock to get the real time: a clock
    #: left a few days off, or reset, still puts each take on its day.
    clock_offset = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Model metadata."""

        db_table = "game_edit_card_import"
        ordering: ClassVar[list[str]] = ["-created_at", "-pk"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["tournament", "folder"],
                condition=~models.Q(folder=""),
                name="card_folder_per_tournament",
            )
        ]

    def __str__(self) -> str:
        """To string representation."""
        return self.name or f"card {self.pk}"

    def file_names(self) -> list[str]:
        """Return every file of the card, as named in the rush folder."""
        return [name for take in self.takes.all() for name in take.files]

    def file_name(self, name: str) -> str:
        """Return a file of the card as named in the rush folder."""
        if not self.folder:
            return name
        return f"{self.folder}_{name}" if self.renamed else f"{self.folder}/{name}"

    @classmethod
    def free_folder(cls, tournament_id: int, name: str) -> str:
        """Return a folder name made from `name`, unused in the tournament.

        Lower case, no accents, an underscore for each run of spaces
        (`Terrain 3 Samedi` -> `terrain_3_samedi`), `_2`, `_3`... when it is
        taken. Empty for a card without a name: no folder.
        """
        base = folder_of(name)
        if not base:
            return ""
        taken = set(
            cls.objects.filter(
                tournament_id=tournament_id, folder__startswith=base
            ).values_list("folder", flat=True)
        )
        folder, n = base, 2
        while folder in taken:
            folder, n = f"{base}_{n}", n + 1
        return folder


class CardTake(models.Model):
    """One take of a card: a recording, split by the camera into chapters."""

    card = models.ForeignKey(CardImport, on_delete=models.CASCADE, related_name="takes")
    #: The take's number for a GoPro, the file's name for another camera.
    take = models.CharField(max_length=40)
    #: Its chapters, in order, as named in the rush folder (`folder/name`).
    files = models.JSONField(default=list)
    #: When the take began, by the camera's clock, as the camera wrote it.
    recorded_at = models.DateTimeField(null=True, blank=True)
    duration = models.FloatField(default=0.0)
    #: Each chapter's length, read in its index when the card was sent: the
    #: games can be placed in the take before its files arrive.
    file_durations = models.JSONField(default=list, blank=True)
    #: Each chapter's light copy (`GL011167.LRV`) in the rush folder, empty
    #: when it has none: lighter to play and to jump in.
    lrv_files = models.JSONField(default=list, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    #: The tournament day the take belongs to, from the corrected clock;
    #: 1 for the first day, 0 when unknown.
    day_number = models.PositiveSmallIntegerField(default=0)
    #: The field, when the card sets it take by take.
    field_number = models.PositiveSmallIntegerField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        """Model metadata."""

        db_table = "game_edit_card_take"
        ordering: ClassVar[list[str]] = ["order", "pk"]

    def __str__(self) -> str:
        """To string representation."""
        return f"{self.card}: take {self.take}"

    @property
    def field(self) -> int:
        """Return the field this take filmed."""
        if self.card.fields_per_take and self.field_number is not None:
            return self.field_number
        return self.card.field_number


class TakeAnalysis(models.Model):
    """The analysis lane's pass over one take: where it stands, what it saw.

    The lane runs in the workers that take the `analysis` kind (`manage.py
    worker`): it samples the take every few seconds and asks the
    game splitter where the games are (`game_autoedit.splitter`).
    """

    class Status(models.TextChoices):
        """Where the pass stands."""

        WAITING = "waiting", gettext_lazy("waiting")
        RUNNING = "running", gettext_lazy("running")
        DONE = "done", gettext_lazy("done")
        FAILED = "failed", gettext_lazy("failed")

    take = models.OneToOneField(
        CardTake, on_delete=models.CASCADE, related_name="analysis"
    )
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.WAITING
    )
    done = models.PositiveIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    #: Where it ran: the graphics card or the processor.
    device = models.CharField(max_length=10, blank=True, default="")
    #: Samples that could not be read.
    missing = models.PositiveIntegerField(default=0)
    #: The splitter's probability for each sample, every `STEP` seconds.
    probabilities = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True, default="")
    #: The worker running it (`core.models.worker.Worker.name`), while it runs.
    worker = models.CharField(max_length=100, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model metadata."""

        db_table = "game_edit_take_analysis"

    def __str__(self) -> str:
        """To string representation."""
        return f"{self.take} ({self.get_status_display()})"


class GameProposal(models.Model):
    """A game the splitter sees in a take, in seconds on the take's timeline."""

    take = models.ForeignKey(
        CardTake, on_delete=models.CASCADE, related_name="proposals"
    )
    start = models.FloatField()
    end = models.FloatField()
    #: The mean probability inside it.
    confidence = models.FloatField()
    order = models.PositiveIntegerField(default=0)
    #: The game made from it once validated.
    game = models.ForeignKey(
        "core.Game",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="proposals",
    )

    class Meta:
        """Model metadata."""

        db_table = "game_edit_game_proposal"
        ordering: ClassVar[list[str]] = ["order", "pk"]

    def __str__(self) -> str:
        """To string representation."""
        return f"{self.take} : {self.start:.0f}-{self.end:.0f} s"


class SplitPreview(models.Model):
    """The games of a take, guessed from its pictures before anything is made.

    The browser reads two frames every few seconds of a take while the card
    is still being looked over, sends them, and the analysis lane answers
    with the games it sees. Nothing of the card exists yet: a take made from
    it later (`take`) gets its answer, and its files are then not read again.
    """

    class Status(models.TextChoices):
        """Where the preview stands."""

        RECEIVING = "receiving", gettext_lazy("receiving the frames")
        WAITING = "waiting", gettext_lazy("waiting")
        RUNNING = "running", gettext_lazy("running")
        DONE = "done", gettext_lazy("done")
        FAILED = "failed", gettext_lazy("failed")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    #: How many samples the take holds, one every `splitter.STEP` seconds.
    samples = models.PositiveIntegerField()
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.RECEIVING
    )
    done = models.PositiveIntegerField(default=0)
    device = models.CharField(max_length=10, blank=True, default="")
    missing = models.PositiveIntegerField(default=0)
    probabilities = models.JSONField(default=list, blank=True)
    #: The games seen: ``[{"start", "end", "confidence"}]``, in seconds.
    proposals = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True, default="")
    #: The take made from it, once the card is sent.
    take = models.OneToOneField(
        CardTake,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="preview",
    )
    #: The worker running it (`core.models.worker.Worker.name`), while it runs.
    worker = models.CharField(max_length=100, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Model metadata."""

        db_table = "game_edit_split_preview"

    def __str__(self) -> str:
        """To string representation."""
        return f"preview {self.id} ({self.status})"
