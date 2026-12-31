"""Find the games in a long take: a day of one field, filmed without stopping.

A take is sampled every `STEP` seconds. Each sample is two frames a tenth of
a second apart, read where a GoPro puts a keyframe (one a second), so that
only a handful of frames are decoded: DINOv2 reads the first, the optical
flow between the two gives the motion. That is what the auto-edit caches
hold for the same instants, so the model learns on the games already cut.

Over a window of a few minutes, the model tells play from what comes before
and after a game: in a long pause inside a game the players are still and
the picture stays the game's; before and after, they warm up, walk, leave.
Its probabilities become proposed games: long enough to be a game, a short
dip inside one ignored.

Measured on 50 days rebuilt from the cut games (2026-11-24): the keyframe
picture alone separates play from the rest at an AUC of 0.91, with the
sampled motion 0.94, as well as reading the motion continuously.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Sequence

    from sklearn.decomposition import PCA
    from sklearn.ensemble import HistGradientBoostingClassifier

#: Seconds between two samples of a take.
STEP = 5
#: The window, in seconds, the model looks at around each sample.
WINDOW = 180
#: Width of the picture embedding kept: DINOv2's CLS token.
CLS = 768
#: Components the picture embedding is reduced to.
COMPONENTS = 16
#: The motion readings kept: the share of each band that moves, the speed
#: of each band, the camera's own speed, how much the picture changed.
MOTION = (3, 7, 11, 0, 4, 8, 12, 13)
#: A sample this likely to be play is inside a game.
THRESHOLD = 0.5
#: A proposed game is at least this long, in seconds.
MIN_GAME = 300
#: A dip shorter than this inside a game does not split it, in seconds.
MAX_DIP = 60
#: The pictures a sample reads, as the caches did: 10 a second, area-scaled.
FRAME_RATE = 10
FRAME_WIDTH = 448
FRAME_HEIGHT = 252


# --------------------------------------------------------------------------
# Features
# --------------------------------------------------------------------------


def window_stats(values: np.ndarray, width: int) -> np.ndarray:
    """Return the mean and spread of each column over a centred window."""
    n = len(values)
    if n == 0:
        return np.zeros((0, values.shape[1] * 2), np.float32)
    padded = np.vstack([np.zeros((1, values.shape[1])), values]).astype(np.float64)
    total, squares = np.cumsum(padded, 0), np.cumsum(padded**2, 0)
    half = width // 2
    low = np.clip(np.arange(n) - half, 0, n)
    high = np.clip(np.arange(n) + half + 1, 0, n)
    count = (high - low)[:, None]
    mean = (total[high] - total[low]) / count
    spread = np.sqrt(np.maximum((squares[high] - squares[low]) / count - mean**2, 0))
    return np.hstack([mean, spread]).astype(np.float32)


def features(
    cls: np.ndarray, motion: np.ndarray, pca: PCA, window: int = WINDOW
) -> np.ndarray:
    """Return the model's input for each sample of a take.

    Args:
        cls: ``(n, 768)`` DINOv2 CLS embeddings, one per sample.
        motion: ``(n, 14)`` motion readings, one per sample.
        pca: the reduction learnt with the model.
        window: seconds around each sample.
    """
    reduced = pca.transform(np.asarray(cls, np.float32))
    unit = reduced / (np.linalg.norm(reduced, axis=1, keepdims=True) + 1e-6)
    change = np.r_[0.0, 1 - (unit[1:] * unit[:-1]).sum(1)][:, None]
    width = max(window // STEP, 1)
    return np.hstack(
        [
            window_stats(reduced, width),
            window_stats(change, width),
            window_stats(np.asarray(motion, np.float32)[:, list(MOTION)], width),
        ]
    )


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------


@dataclass
class Splitter:
    """The reduction and the classifier, learnt together, and their settings."""

    pca: PCA
    classifier: HistGradientBoostingClassifier
    window: int = WINDOW
    trained_on: dict[str, Any] = field(default_factory=dict)

    def probabilities(self, cls: np.ndarray, motion: np.ndarray) -> np.ndarray:
        """Return, for each sample, how likely it is to be inside a game."""
        if len(cls) == 0:
            return np.zeros(0, np.float32)
        x = features(cls, motion, self.pca, self.window)
        probabilities: np.ndarray = self.classifier.predict_proba(x)[:, 1]
        return probabilities.astype(np.float32)

    def save(self, path: Path) -> None:
        """Write the model to `path`."""
        import joblib

        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".partial")
        joblib.dump(self, tmp)
        tmp.replace(path)

    @staticmethod
    def load(path: Path) -> Splitter:
        """Read a model written by `save`."""
        import joblib

        model = joblib.load(path)
        if not isinstance(model, Splitter):
            raise TypeError(f"{path} does not hold a splitting model")
        return model


def model_path() -> Path:
    """Return where the trained model lives, in the auto-edit cache."""
    from game_autoedit.config import Paths

    return Paths().root / "splitter" / "model.joblib"


@dataclass(frozen=True)
class TrainingDay:
    """A day of samples, with what each is: 1 play, 0 not, -1 not counted."""

    group: str
    cls: np.ndarray
    motion: np.ndarray
    labels: np.ndarray


def train(days: Sequence[TrainingDay], *, window: int = WINDOW) -> Splitter:
    """Learn the reduction and the classifier from labelled days."""
    from sklearn.decomposition import PCA
    from sklearn.ensemble import HistGradientBoostingClassifier

    pca = PCA(COMPONENTS, random_state=0).fit(
        np.vstack([day.cls[::6] for day in days]).astype(np.float32)
    )
    xs, ys = [], []
    for day in days:
        x = features(day.cls, day.motion, pca, window)
        keep = day.labels >= 0
        xs.append(x[keep])
        ys.append(day.labels[keep])
    classifier = HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.05, random_state=0
    ).fit(np.vstack(xs), np.concatenate(ys))
    return Splitter(
        pca=pca,
        classifier=classifier,
        window=window,
        trained_on={
            "days": len(days),
            "samples": int(sum(len(y) for y in ys)),
            "groups": sorted({day.group for day in days}),
        },
    )


# --------------------------------------------------------------------------
# Proposed games
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Proposal:
    """A game the model sees in a take, in seconds on the take's timeline."""

    start: float
    end: float
    #: The mean probability inside it: how sure the model is.
    confidence: float


def propose(
    probabilities: np.ndarray,
    *,
    min_game: float = MIN_GAME,
    max_dip: float = MAX_DIP,
    length: float | None = None,
) -> list[Proposal]:
    """Turn sample probabilities into games: long enough, a short dip ignored.

    A sample stands for the `STEP` seconds after it: a game running to the
    last one would end past the take. `length`, the take's, keeps it in.
    """
    spans: list[list[int]] = []
    start = None
    for index, inside in enumerate(probabilities > THRESHOLD):
        if inside and start is None:
            start = index
        elif not inside and start is not None:
            spans.append([start, index])
            start = None
    if start is not None:
        spans.append([start, len(probabilities)])
    merged: list[list[int]] = []
    for span in spans:
        if merged and (span[0] - merged[-1][1]) * STEP <= max_dip:
            merged[-1][1] = span[1]
        else:
            merged.append(span)

    def end_of(index: int) -> float:
        end = float(index * STEP)
        return end if length is None else min(end, float(length))

    return [
        Proposal(
            start=float(a * STEP),
            end=end_of(b),
            confidence=float(probabilities[a:b].mean()),
        )
        for a, b in merged
        if (b - a) * STEP >= min_game
    ]


# --------------------------------------------------------------------------
# Reading a take
# --------------------------------------------------------------------------


def sample_times(durations: Sequence[float]) -> list[tuple[int, float]]:
    """Return every sample of a take: which file, and when in it.

    The samples run every `STEP` seconds over the take, chapters end to end;
    a sample too close to its file's end to hold two frames is skipped.
    """
    samples: list[tuple[int, float]] = []
    start = 0.0
    total = sum(durations)
    t = 0.0
    index = 0
    while t < total and index < len(durations):
        while index < len(durations) and t >= start + durations[index]:
            start += durations[index]
            index += 1
        if index >= len(durations):
            break
        local = t - start
        if local <= durations[index] - 2 / FRAME_RATE:
            samples.append((index, local))
        t += STEP
    return samples


def read_pair(path: Path, at: float) -> np.ndarray | None:
    """Return the two frames a sample reads, or None when they cannot be.

    The seek lands on the keyframe at `at` (a GoPro writes one a second), so
    only a few frames are decoded.
    """
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-ss",
        f"{at:.3f}",
        "-i",
        str(path),
        "-an",
        "-vf",
        f"fps={FRAME_RATE},scale={FRAME_WIDTH}:{FRAME_HEIGHT}:flags=area",
        "-frames:v",
        "2",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    try:
        raw = subprocess.run(
            command, capture_output=True, check=True, timeout=60
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    size = FRAME_WIDTH * FRAME_HEIGHT * 3
    if len(raw) < 2 * size:
        return None
    return np.frombuffer(raw[: 2 * size], np.uint8).reshape(
        2, FRAME_HEIGHT, FRAME_WIDTH, 3
    )


@dataclass
class TakeSamples:
    """What a take's samples hold: the CLS and the motion, one row each."""

    cls: np.ndarray
    motion: np.ndarray
    #: The samples that could not be read: kept as the one before.
    missing: int = 0


def read_take(
    files: Sequence[Path],
    durations: Sequence[float],
    encoder: Any,
    *,
    batch: int = 32,
    readers: int = 4,
    progress: Callable[[int, int], None] | None = None,
) -> TakeSamples:
    """Sample a take, chapters end to end, and encode its samples.

    Args:
        files: the take's chapters, in order.
        durations: their lengths, in seconds.
        encoder: DINOv2 (`encode_frames`), on its device.
        batch: samples encoded at once.
        readers: samples read at once: each is an ffmpeg seeking in a file,
            mostly waiting on the disk.
        progress: told `(done, total)` as the samples are read.
    """
    from concurrent.futures import ThreadPoolExecutor

    samples = sample_times(durations)

    def batches() -> Iterator[list[np.ndarray | None]]:
        with ThreadPoolExecutor(max_workers=readers) as pool:
            for first in range(0, len(samples), batch):
                rows = range(first, min(first + batch, len(samples)))
                yield list(
                    pool.map(
                        lambda row: read_pair(
                            Path(files[samples[row][0]]), samples[row][1]
                        ),
                        rows,
                    )
                )

    return encode_samples(batches(), len(samples), encoder, progress=progress)


def encode_samples(
    batches: Iterable[Sequence[np.ndarray | None]],
    total: int,
    encoder: Any,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> TakeSamples:
    """Encode a take's samples, given in order as batches of frame pairs.

    A pair is ``(2, 252, 448, 3)`` RGB, None when it could not be read: such
    a sample takes the one before it.
    """
    from game_autoedit.encoders.motion import DIM, MotionReader

    cls = np.zeros((total, CLS), np.float16)
    motion = np.zeros((total, DIM), np.float16)
    read = np.zeros(total, bool)
    row = 0
    for pairs in batches:
        good = [
            (row + offset, pair)
            for offset, pair in enumerate(pairs)
            if pair is not None and row + offset < total
        ]
        if good:
            encoded = encoder.encode_frames(np.stack([pair[0] for _, pair in good]))
            for (index, pair), embedding in zip(good, encoded, strict=True):
                cls[index] = embedding[:CLS]
                motion[index] = MotionReader(rate=FRAME_RATE).read(pair)[1]
                read[index] = True
        row = min(row + len(pairs), total)
        if progress is not None:
            progress(row, total)
    missing = int((~read).sum())
    for index in range(1, total):
        if not read[index] and read[index - 1]:
            cls[index], motion[index] = cls[index - 1], motion[index - 1]
            read[index] = True
    return TakeSamples(cls=cls, motion=motion, missing=missing)
