"""Games guessed from a take's pictures, before its card or its files exist.

While a card is looked over in the browser, the page reads, every
`splitter.STEP` seconds of each take, the two frames a tenth of a second
apart that the analysis lane would read from the files. Browsers do not
decode HEVC everywhere: the page reads the file's index and sends, as they
are, the bytes of the keyframe at that instant and of the few frames after
it (a *run*); the lane decodes them with ffmpeg, as it would the file. A
file the page cannot index comes as two JPEGs a sample instead. The lane
encodes the pairs and answers with the games it sees: proposed within
minutes, while the files themselves take hours to arrive.

The pictures wait in the local staging folder, one folder per preview, and
go once read. A preview nobody picked up is dropped after `KEEP`.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import shutil
import subprocess
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import numpy as np
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from django.core.files.uploadedfile import UploadedFile

    from core.models.card import CardTake, SplitPreview

logger = logging.getLogger(__name__)

#: A preview is kept this long after it was asked for.
KEEP = timedelta(days=2)
#: The longest take a preview takes: a day and a half of samples.
MAX_SAMPLES = 36 * 3600 // 5
#: The largest picture accepted, in bytes.
MAX_FRAME_BYTES = 2 * 1024**2
#: The largest batch of runs accepted, in bytes.
MAX_RUNS_BYTES = 256 * 1024**2
#: The codecs a run can be in, and ffmpeg's name of their raw stream.
RAW_FORMATS = {"hevc": "hevc", "h264": "h264"}


class PreviewError(ValueError):
    """A preview's pictures that cannot be taken, with the reason."""


def preview_dir(preview: SplitPreview) -> Path:
    """Return the folder holding a preview's pictures."""
    from core.utils.rush_upload import staging_root

    return staging_root() / ".previews" / str(preview.id)


def _frame_path(preview: SplitPreview, row: int, which: str) -> Path:
    return preview_dir(preview) / f"{row:06d}{which}.jpg"


def save_frames(
    preview: SplitPreview, rows: list[int], frames: list[UploadedFile]
) -> int:
    """Keep the pictures of some samples: for each row, its two frames.

    `frames` holds the first and second frame of each row in turn. Returns
    how many samples the preview now holds.
    """
    from core.models.card import SplitPreview

    if preview.status != SplitPreview.Status.RECEIVING:
        raise PreviewError(gettext("This preview no longer takes frames."))
    if len(frames) != 2 * len(rows):
        raise PreviewError(gettext("Two frames are needed per instant."))
    if any(not 0 <= row < preview.samples for row in rows):
        raise PreviewError(gettext("Instant outside the take."))
    folder = preview_dir(preview)
    folder.mkdir(parents=True, exist_ok=True)
    for index, row in enumerate(rows):
        for which, frame in zip("ab", frames[2 * index : 2 * index + 2], strict=True):
            if frame.size is None or frame.size > MAX_FRAME_BYTES:
                raise PreviewError(gettext("Frame too large."))
            with _frame_path(preview, row, which).open("wb") as out:
                for chunk in frame.chunks():
                    out.write(chunk)
    return len(_held_rows(preview))


def save_runs(preview: SplitPreview, meta: dict[str, Any], data: UploadedFile) -> int:
    """Keep a batch of runs: the frames' bytes as in the file, and what they are.

    `meta` is ``{"codec", "config" (the hvcC/avcC, base64), "samples":
    [{"row", "sizes", "a", "b"}]}``: each sample's run is `sizes` frames,
    one after another in `data`, decoding from a keyframe; `a` and `b` are
    the frames it reads, counted in display order. Returns how many samples
    the preview holds.
    """
    from core.models.card import SplitPreview

    if preview.status != SplitPreview.Status.RECEIVING:
        raise PreviewError(gettext("This preview no longer takes frames."))
    samples = meta.get("samples")
    if meta.get("codec") not in RAW_FORMATS or not isinstance(samples, list):
        raise PreviewError(gettext("Batch badly described."))
    try:
        base64.b64decode(meta.get("config", ""), validate=True)
        rows = [int(sample["row"]) for sample in samples]
        total = sum(int(size) for sample in samples for size in sample["sizes"])
        for sample in samples:
            if not 0 <= int(sample["a"]) < int(sample["b"]) < len(sample["sizes"]):
                raise PreviewError(gettext("Frames of an instant outside their run."))
    except (KeyError, TypeError, ValueError) as exc:
        raise PreviewError(gettext("Batch badly described.")) from exc
    if not samples or any(not 0 <= row < preview.samples for row in rows):
        raise PreviewError(gettext("Instant outside the take."))
    if data.size != total or total > MAX_RUNS_BYTES:
        raise PreviewError(gettext("The bytes do not make the frames announced."))
    folder = preview_dir(preview)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"runs{min(rows):06d}"
    with (folder / f"{name}.bin").open("wb") as out:
        for chunk in data.chunks():
            out.write(chunk)
    (folder / f"{name}.json").write_text(json.dumps(meta))
    return len(_held_rows(preview))


def _held_rows(preview: SplitPreview) -> set[int]:
    folder = preview_dir(preview)
    rows = {int(path.name[:6]) for path in folder.glob("[0-9]*b.jpg")}
    for path in folder.glob("runs*.json"):
        rows.update(int(s["row"]) for s in json.loads(path.read_text())["samples"])
    return rows


def parameter_sets(codec: str, config: bytes) -> tuple[bytes, int]:
    """Return a codec configuration's parameter sets as Annex B, and its NAL length size."""
    start = b"\x00\x00\x00\x01"
    sets = []
    if codec == "hevc":
        length_size = (config[21] & 3) + 1
        pos = 23
        for _ in range(config[22]):
            count = int.from_bytes(config[pos + 1 : pos + 3])
            pos += 3
            for _ in range(count):
                size = int.from_bytes(config[pos : pos + 2])
                sets.append(config[pos + 2 : pos + 2 + size])
                pos += 2 + size
    else:
        length_size = (config[4] & 3) + 1
        pos = 6
        for _ in range(config[5] & 0x1F):
            size = int.from_bytes(config[pos : pos + 2])
            sets.append(config[pos + 2 : pos + 2 + size])
            pos += 2 + size
        count = config[pos]
        pos += 1
        for _ in range(count):
            size = int.from_bytes(config[pos : pos + 2])
            sets.append(config[pos + 2 : pos + 2 + size])
            pos += 2 + size
    return b"".join(start + nal for nal in sets), length_size


def annex_b(frame: bytes, length_size: int) -> bytes:
    """Return a frame's length-prefixed NAL units with start codes instead."""
    out = []
    pos = 0
    while pos + length_size <= len(frame):
        size = int.from_bytes(frame[pos : pos + length_size])
        pos += length_size
        out.append(b"\x00\x00\x00\x01" + frame[pos : pos + size])
        pos += size
    return b"".join(out)


def decode_runs(meta: dict[str, Any], data: bytes) -> dict[int, np.ndarray | None]:
    """Decode a batch of runs with ffmpeg; return each sample's pair by row.

    The runs go one after another in one raw stream, each from its keyframe
    and the parameter sets: ffmpeg gives their frames run after run, each in
    display order. A batch that does not decode to as many frames as it
    holds gives no pair at all.
    """
    from game_autoedit.splitter import FRAME_HEIGHT, FRAME_WIDTH

    codec = meta["codec"]
    sets, length_size = parameter_sets(codec, base64.b64decode(meta["config"]))
    stream = []
    pos = 0
    for sample in meta["samples"]:
        stream.append(sets)
        for size in sample["sizes"]:
            stream.append(annex_b(data[pos : pos + size], length_size))
            pos += size
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-f",
        RAW_FORMATS[codec],
        "-i",
        "pipe:0",
        "-an",
        "-fps_mode",
        "passthrough",
        "-vf",
        f"scale={FRAME_WIDTH}:{FRAME_HEIGHT}:flags=area",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "pipe:1",
    ]
    rows = [int(sample["row"]) for sample in meta["samples"]]
    try:
        raw = subprocess.run(
            command,
            input=b"".join(stream),
            capture_output=True,
            check=True,
            timeout=300,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        logger.exception("Decoding a preview batch")
        return dict.fromkeys(rows)
    size = FRAME_WIDTH * FRAME_HEIGHT * 3
    frames = np.frombuffer(raw[: len(raw) // size * size], np.uint8).reshape(
        -1, FRAME_HEIGHT, FRAME_WIDTH, 3
    )
    expected = sum(len(sample["sizes"]) for sample in meta["samples"])
    if len(frames) != expected:
        logger.warning("Preview batch: %s frames for %s", len(frames), expected)
        return dict.fromkeys(rows)
    pairs: dict[int, np.ndarray | None] = {}
    first = 0
    for row, sample in zip(rows, meta["samples"], strict=True):
        pairs[row] = np.stack(
            [frames[first + int(sample["a"])], frames[first + int(sample["b"])]]
        )
        first += len(sample["sizes"])
    return pairs


def finish(preview: SplitPreview) -> None:
    """Put a preview whose pictures are all sent in the analysis queue."""
    from core.models.card import SplitPreview

    SplitPreview.objects.filter(
        pk=preview.pk, status=SplitPreview.Status.RECEIVING
    ).update(status=SplitPreview.Status.WAITING)


def _read_jpeg(path: Path) -> np.ndarray | None:
    from PIL import Image

    from game_autoedit.splitter import FRAME_HEIGHT, FRAME_WIDTH

    try:
        with Image.open(io.BytesIO(path.read_bytes())) as image:
            picture = image.convert("RGB")
            if picture.size != (FRAME_WIDTH, FRAME_HEIGHT):
                picture = picture.resize(
                    (FRAME_WIDTH, FRAME_HEIGHT), Image.Resampling.BOX
                )
            return np.asarray(picture, np.uint8)
    except (OSError, ValueError):
        return None


def read_pairs(
    preview: SplitPreview, batch: int = 32
) -> Iterator[list[np.ndarray | None]]:
    """Yield the preview's samples in order, as batches of frame pairs.

    A sample comes from its run when it was sent as one, else from its two
    JPEGs; a batch of runs is decoded when its first sample is reached.
    """
    folder = preview_dir(preview)
    batches = {}
    for path in folder.glob("runs*.json"):
        meta = json.loads(path.read_text())
        for sample in meta["samples"]:
            batches[int(sample["row"])] = path
    decoded: dict[int, np.ndarray | None] = {}
    done: set[Any] = set()
    for first in range(0, preview.samples, batch):
        pairs: list[np.ndarray | None] = []
        for row in range(first, min(first + batch, preview.samples)):
            source = batches.get(row)
            if source is not None:
                if source not in done:
                    done.add(source)
                    decoded = decode_runs(
                        json.loads(source.read_text()),
                        source.with_suffix(".bin").read_bytes(),
                    )
                pairs.append(decoded.get(row))
                continue
            a = _read_jpeg(_frame_path(preview, row, "a"))
            b = _read_jpeg(_frame_path(preview, row, "b"))
            pairs.append(None if a is None or b is None else np.stack([a, b]))
        yield pairs


def claim(worker: str = "") -> SplitPreview | None:
    """Take the oldest preview waiting, marking it under way by `worker`."""
    from core.models.card import SplitPreview

    with transaction.atomic():
        preview = (
            SplitPreview.objects.filter(status=SplitPreview.Status.WAITING)
            .order_by("created_at")
            .first()
        )
        if preview is None:
            return None
        if not SplitPreview.objects.filter(
            pk=preview.pk, status=SplitPreview.Status.WAITING
        ).update(
            status=SplitPreview.Status.RUNNING,
            started_at=timezone.now(),
            worker=worker,
        ):
            return None
    preview.refresh_from_db()
    return preview


def reset_interrupted(workers: list[str] | None = None) -> int:
    """Put back in the queue the previews stopped workers left under way.

    `workers` names the workers gone; None stands for every preview under way.
    """
    from core.models.card import SplitPreview

    running = SplitPreview.objects.filter(status=SplitPreview.Status.RUNNING)
    if workers is not None:
        running = running.filter(worker__in=workers)
    return running.update(
        status=SplitPreview.Status.WAITING, started_at=None, worker=""
    )


def give_to_take(preview: SplitPreview, take: CardTake) -> None:
    """Make a finished preview the take's analysis: its files are not read."""
    from core.models.card import GameProposal, SplitPreview, TakeAnalysis

    if preview.status != SplitPreview.Status.DONE:
        return
    # The pictures say how many samples, not how long the take: its length,
    # read at sending, keeps a game running to its end inside it.
    length = sum(take.file_durations or []) or take.duration or None
    with transaction.atomic():
        take.proposals.all().delete()
        GameProposal.objects.bulk_create(
            GameProposal(
                take=take,
                start=game["start"],
                end=min(game["end"], length) if length else game["end"],
                confidence=game["confidence"],
                order=order,
            )
            for order, game in enumerate(preview.proposals)
        )
        TakeAnalysis.objects.update_or_create(
            take=take,
            defaults={
                "status": TakeAnalysis.Status.DONE,
                "done": preview.samples,
                "total": preview.samples,
                "device": preview.device,
                "missing": preview.missing,
                "probabilities": preview.probabilities,
                "error": "",
                "started_at": preview.started_at,
                "finished_at": preview.finished_at,
            },
        )


def attach(preview: SplitPreview, take: CardTake) -> None:
    """Make a preview the one of a take already sent, in place of any other.

    Its games become the take's once it is analysed, now if it already is.
    """
    from core.models.card import SplitPreview

    with transaction.atomic():
        SplitPreview.objects.filter(take=take).exclude(pk=preview.pk).update(take=None)
        preview.take = take
        preview.save(update_fields=["take"])
    give_to_take(preview, take)


def run(preview: SplitPreview, splitter: Any, encoder: Any, device: str) -> None:
    """Analyse a preview's pictures and record the games they show."""
    from core.models.card import SplitPreview
    from game_autoedit.splitter import encode_samples, propose

    def progress(done: int, _total: int) -> None:
        SplitPreview.objects.filter(pk=preview.pk).update(done=done)

    try:
        SplitPreview.objects.filter(pk=preview.pk).update(device=device)
        samples = encode_samples(
            read_pairs(preview), preview.samples, encoder, progress=progress
        )
        probabilities = splitter.probabilities(samples.cls, samples.motion)
        proposals = propose(probabilities)
    except Exception as exc:  # the lane must outlive any one preview
        logger.exception("Preview %s", preview.pk)
        SplitPreview.objects.filter(pk=preview.pk).update(
            status=SplitPreview.Status.FAILED,
            error=str(exc)[:2000],
            finished_at=timezone.now(),
        )
        return
    finally:
        shutil.rmtree(preview_dir(preview), ignore_errors=True)
    SplitPreview.objects.filter(pk=preview.pk).update(
        status=SplitPreview.Status.DONE,
        device=device,
        missing=samples.missing,
        probabilities=[round(float(p), 3) for p in probabilities],
        proposals=[
            {
                "start": game.start,
                "end": game.end,
                "confidence": round(game.confidence, 3),
            }
            for game in proposals
        ],
        finished_at=timezone.now(),
    )
    preview.refresh_from_db()
    if preview.take is not None:
        give_to_take(preview, preview.take)


def drop_old(now: Any = None) -> int:
    """Delete the previews older than `KEEP`, and their pictures."""
    from core.models.card import SplitPreview

    old = SplitPreview.objects.filter(
        created_at__lt=(now or timezone.now()) - KEEP, take__isnull=True
    )
    count = 0
    for preview in old:
        shutil.rmtree(preview_dir(preview), ignore_errors=True)
        preview.delete()
        count += 1
    return count
