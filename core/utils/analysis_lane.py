"""The analysis lane: finds the games in the takes of the cards sent whole.

It runs in the workers that take the `analysis` kind (`manage.py worker`,
see `core.utils.workers`), apart from the encoding ones: an archive can take
an hour and a half, and a card's games are wanted while its files are still
arriving. On the graphics card, it shares the `gpu` lane with the ML cuts. The
process is niced and reads with few threads: it never stands in the way of
the server. It runs on the graphics card when the card has memory to spare,
on the processor otherwise.

A take is analysed once all its files are in place, unless the pictures
the browser sent beforehand already told its games (`split_preview`): those
previews come first, someone is waiting on the page. The pass is recorded in
`TakeAnalysis`: a restart puts a pass that was under way back in the queue.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from django.db import transaction
from django.utils import timezone

if TYPE_CHECKING:
    from pathlib import Path

    from core.models.card import CardTake, SplitPreview, TakeAnalysis

logger = logging.getLogger(__name__)

#: The graphics card is used when it has at least this much memory free.
GPU_FREE_BYTES = 2 * 1024**3
#: Threads the processor gets when the pass runs there.
CPU_THREADS = 4


def take_paths(take: CardTake) -> list[Path]:
    """Return the take's files, where they lie in the rush folder."""
    from core.utils.game_files import rush_dir

    folder = rush_dir(take.card.tournament)
    return [folder / name for name in take.files]


def take_is_complete(take: CardTake) -> bool:
    """Tell whether every file of the take is recorded in the rush folder."""
    from core.models.disk_check import TournamentFile

    paths = [str(path) for path in take_paths(take)]
    return bool(paths) and TournamentFile.objects.filter(path__in=paths).count() == len(
        set(paths)
    )


def enqueue_ready_takes() -> list[int]:
    """Queue every take whose files are all in place and not yet analysed."""
    from core.models.card import CardTake, TakeAnalysis

    queued = []
    for take in CardTake.objects.filter(analysis__isnull=True).select_related(
        "card__tournament"
    ):
        if take_is_complete(take):
            TakeAnalysis.objects.get_or_create(take=take)
            queued.append(take.pk)
    return queued


def requeue(card_pk: int) -> tuple[int, list[int]]:
    """Analyse the card's complete takes again.

    Returns how many were queued, and the takes left out: their files are not
    all on the server, the lane cannot read them (the page sends their
    pictures instead, `split_preview.attach`).
    """
    from core.models.card import CardTake, TakeAnalysis

    count = 0
    without_files = []
    for take in CardTake.objects.filter(card_id=card_pk).select_related(
        "card__tournament"
    ):
        if not take_is_complete(take):
            without_files.append(take.pk)
            continue
        take.proposals.all().delete()
        TakeAnalysis.objects.update_or_create(
            take=take,
            defaults={
                "status": TakeAnalysis.Status.WAITING,
                "done": 0,
                "total": 0,
                "error": "",
                "probabilities": [],
                "started_at": None,
                "finished_at": None,
            },
        )
        count += 1
    return count, without_files


def reset_interrupted(workers: list[str] | None = None) -> int:
    """Put back in the queue the passes stopped workers left under way.

    `workers` names the workers gone; None stands for every pass under way.
    """
    from core.models.card import TakeAnalysis

    running = TakeAnalysis.objects.filter(status=TakeAnalysis.Status.RUNNING)
    if workers is not None:
        running = running.filter(worker__in=workers)
    return running.update(
        status=TakeAnalysis.Status.WAITING, started_at=None, worker=""
    )


def next_waiting() -> TakeAnalysis | None:
    """Return the pass the lane would take next, without taking it."""
    from core.models.card import TakeAnalysis

    return (
        TakeAnalysis.objects.filter(status=TakeAnalysis.Status.WAITING)
        .order_by("created_at", "pk")
        .first()
    )


def claim(worker: str = "") -> TakeAnalysis | None:
    """Take the oldest waiting pass, marking it under way by `worker`."""
    from core.models.card import TakeAnalysis

    with transaction.atomic():
        analysis = next_waiting()
        if analysis is None:
            return None
        updated = TakeAnalysis.objects.filter(
            pk=analysis.pk, status=TakeAnalysis.Status.WAITING
        ).update(
            status=TakeAnalysis.Status.RUNNING,
            started_at=timezone.now(),
            worker=worker,
        )
        if not updated:
            return None
    analysis.refresh_from_db()
    return analysis


def choose_device() -> Any:
    """Return the graphics card when it has memory to spare, else the processor."""
    import torch

    if torch.cuda.is_available():
        try:
            free, _ = torch.cuda.mem_get_info()
        except RuntimeError:
            free = 0
        if free >= GPU_FREE_BYTES:
            return torch.device("cuda")
    torch.set_num_threads(CPU_THREADS)
    return torch.device("cpu")


def _durations(paths: list[Path]) -> list[float]:
    """Return each file's length: recorded at its arrival, else probed."""
    from core.models.disk_check import TournamentFile
    from core.utils.media_probe import media_info

    known = dict(
        TournamentFile.objects.filter(path__in=[str(p) for p in paths])
        .exclude(duration=None)
        .values_list("path", "duration")
    )
    missing = [p for p in paths if str(p) not in known]
    if missing:
        for path, info in zip(missing, media_info(missing), strict=True):
            if info is None:
                raise OSError(f"Unreadable duration: {path.name}")
            known[str(path)] = info.duration
    return [float(cast("float", known[str(p)])) for p in paths]


def _load_splitter() -> Any:
    """Return the trained splitter, or raise with what to do."""
    from game_autoedit.splitter import Splitter, model_path

    path = model_path()
    if not path.exists():
        raise FileNotFoundError(f"No splitting model: {path} is missing.")
    return Splitter.load(path)


class Lane:
    """What a worker keeps loaded between passes: the model and the encoder."""

    def __init__(self) -> None:
        """Load lazily, at the first pass."""
        self._encoders: dict[str, Any] = {}

    def encoder(self, device: Any) -> Any:
        """Return DINOv2 on `device`, loaded once per device."""
        from game_autoedit.encoders.base import build_encoder, spec_for_key

        if device.type not in self._encoders:
            self._encoders[device.type] = build_encoder(
                spec_for_key("dinov2_archive"), device
            )
        return self._encoders[device.type]

    def run_preview(self, preview: SplitPreview) -> None:
        """Analyse the pictures a browser sent for a take."""
        from core.models.card import SplitPreview
        from core.utils import split_preview

        try:
            splitter = _load_splitter()
            device = choose_device()
            encoder = self.encoder(device)
        except Exception as exc:  # the lane must outlive any one preview
            logger.exception("Preview %s", preview.pk)
            SplitPreview.objects.filter(pk=preview.pk).update(
                status=SplitPreview.Status.FAILED,
                error=str(exc)[:2000],
                finished_at=timezone.now(),
            )
            return
        split_preview.run(preview, splitter, encoder, device.type)

    def run(self, analysis: TakeAnalysis) -> None:
        """Analyse a take and record the games it holds."""
        from core.models.card import GameProposal, TakeAnalysis
        from game_autoedit.splitter import propose, read_take

        try:
            splitter = _load_splitter()
            take = analysis.take
            paths = take_paths(take)
            durations = _durations(paths)
            device = choose_device()
            analysis.device = device.type
            analysis.save(update_fields=["device"])

            def progress(done: int, total: int) -> None:
                TakeAnalysis.objects.filter(pk=analysis.pk).update(
                    done=done, total=total
                )

            samples = read_take(
                paths, durations, self.encoder(device), progress=progress
            )
            probabilities = splitter.probabilities(samples.cls, samples.motion)
            proposals = propose(probabilities, length=sum(durations))
        except Exception as exc:  # the lane must outlive any one take
            logger.exception("Analysis of take %s", analysis.take_id)
            TakeAnalysis.objects.filter(pk=analysis.pk).update(
                status=TakeAnalysis.Status.FAILED,
                error=str(exc)[:2000],
                finished_at=timezone.now(),
            )
            return
        with transaction.atomic():
            take.proposals.all().delete()
            GameProposal.objects.bulk_create(
                GameProposal(
                    take=take,
                    start=proposal.start,
                    end=proposal.end,
                    confidence=proposal.confidence,
                    order=order,
                )
                for order, proposal in enumerate(proposals)
            )
            TakeAnalysis.objects.filter(pk=analysis.pk).update(
                status=TakeAnalysis.Status.DONE,
                missing=samples.missing,
                probabilities=[round(float(p), 3) for p in probabilities],
                finished_at=timezone.now(),
            )
