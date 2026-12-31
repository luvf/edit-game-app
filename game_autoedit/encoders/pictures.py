"""One read of a game's pictures, for DINOv2 and for the motion together.

Decoding is what a pass over the archives costs: their AV1 decodes on the
processor, at a third of real time for one game. What is computed from the
frames costs little beside it, so both picture caches come from the same
decoding. Several games are read at once — one decoder does not fill the
processor, six nearly do — and the card is shared under a lock.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from game_autoedit.data.video import prefetched, read_frames
from game_autoedit.encoders.dinov2 import FRAME_HEIGHT, FRAME_WIDTH
from game_autoedit.encoders.motion import DIM, MotionReader

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from game_autoedit.encoders.dinov2 import DinoV2Encoder


@dataclass
class Pictures:
    """A game's picture caches: DINOv2's embeddings and the motion, aligned."""

    embeddings: np.ndarray
    motion: np.ndarray


def read_pictures(  # noqa: PLR0913
    sources: Sequence[Path],
    encoder: DinoV2Encoder | None,
    *,
    rate: float,
    lags: tuple[int, ...] = (1,),
    card: threading.Lock | None = None,
    batch: int = 64,
    trim_start: float = 0.0,
    trim_end: float | None = None,
) -> Pictures:
    """Decode a game once and return both of its picture caches.

    Args:
        sources: the files to read, in timeline order.
        encoder: DINOv2, already on its device; None to read the motion only.
        rate: pictures per second, for both caches.
        lags: frame distances the motion is read at (see `MotionReader`).
        card: held around each pass on the graphics card, when several games
            share it.
        batch: frames per batch.
        trim_start: where the game begins in the first file, in seconds.
        trim_end: where it stops in the last file; None, at its end.
    """
    card = card or threading.Lock()
    reader = MotionReader(rate=rate, lags=lags)
    embeddings: list[np.ndarray] = []
    motion: list[np.ndarray] = []
    for frames in prefetched(
        read_frames(
            sources,
            rate=rate,
            width=FRAME_WIDTH,
            height=FRAME_HEIGHT,
            batch=batch,
            trim_start=trim_start,
            trim_end=trim_end,
        )
    ):
        motion.append(reader.read(frames))
        if encoder is not None:
            with card:
                embeddings.append(encoder.encode_frames(frames))
    if not motion:
        return Pictures(
            np.zeros((0, encoder.dim if encoder else 0), np.float16),
            np.zeros((0, DIM * len(lags)), np.float16),
        )
    return Pictures(
        np.concatenate(embeddings) if embeddings else np.zeros((0, 0), np.float16),
        np.concatenate(motion),
    )
