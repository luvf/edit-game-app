"""How the players move: a few numbers per instant, read from optical flow.

DINOv2 describes each picture on its own; what tells a point's start and end
apart is motion. At a start everyone runs at once, the outer thirds of the
picture towards the middle; at the end play stops, and the players walk or
gather; at a side switch they walk across the whole field.

Between consecutive frames, a dense optical flow says how far, and which way,
each part of the picture moved. The camera's own movement — a pan, the wind —
moves everything alike, so the median flow of the frame is taken out first.
What is left is summarised over the same three vertical bands as DINOv2:

- per band: the mean speed, the mean horizontal and vertical motion, and the
  share of the band that moves;
- for the whole frame: the camera's own speed, and how much the picture
  changed at all.

Speeds are in pixels per second at `WIDTH`, so a cache keeps its meaning
whatever rate it was read at, and logged: a run and a stroll differ by a
factor, not a difference.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

#: The size the flow is computed at: enough to see a player run, small
#: enough to cost a few milliseconds a frame.
WIDTH = 224
HEIGHT = 126
BANDS = 3
#: Faster than this, in pixels per second, a pixel counts as moving. The
#: players are small at this size: in a pause nine pixels in ten stay under
#: 0.6 px/s, at a start one in ten passes 8.
MOVING = 5.0
#: Farneback's refinement passes: two cost 3 ms a frame on one core against
#: 5 for three, and the readings are averages over a band, which the third
#: pass hardly moves.
ITERATIONS = 2

#: The numbers kept per instant, in order.
FEATURES: tuple[str, ...] = (
    *(
        f"{band}_{reading}"
        for band in ("left", "centre", "right")
        for reading in ("speed", "dx", "dy", "moving")
    ),
    "camera_speed",
    "change",
)
DIM = len(FEATURES)

#: Frames back the flow is taken from, by cache tag. The default is the
#: previous frame; `archive3` adds half a second and a second at 10 frames a
#: second, to see a run and not only a step. The first block of readings is
#: always the previous frame's, so what reads a column by name still works.
LAGS_BY_TAG: dict[str, tuple[int, ...]] = {"archive3": (1, 5, 10)}


def lags_for_tag(tag: str) -> tuple[int, ...]:
    """Return the frame distances a cache of this tag is read at."""
    return LAGS_BY_TAG.get(tag, (1,))


def _signed_log(values: np.ndarray) -> np.ndarray:
    """Return a log of magnitude that keeps the sign."""
    signed: np.ndarray = np.sign(values) * np.log1p(np.abs(values))
    return signed


@dataclass
class MotionReader:
    """Turns a game's frames, in order, into one motion vector per frame.

    Keeps the last frames between batches: the first frame of a batch is
    compared with the last ones of the batch before. A frame with nothing that
    far back to compare with reads as still. With several `lags` the readings
    of each follow one another: ``DIM`` values per lag.
    """

    rate: float
    lags: tuple[int, ...] = (1,)
    history: list[np.ndarray] = field(default_factory=list, repr=False)

    def read(self, frames: np.ndarray) -> np.ndarray:
        """Return ``(len(frames), DIM)`` float16 motion features.

        Args:
            frames: ``(n, height, width, 3)`` uint8 RGB frames, the next ones
                of the game.
        """
        import cv2

        # Several games are read at once, each on its own thread: one core
        # each, rather than every thread fighting for all of them.
        cv2.setNumThreads(1)
        rows = np.zeros((len(frames), DIM * len(self.lags)), dtype=np.float32)
        for index, frame in enumerate(frames):
            gray = cv2.cvtColor(
                cv2.resize(frame, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA),
                cv2.COLOR_RGB2GRAY,
            )
            for position, lag in enumerate(self.lags):
                if len(self.history) >= lag:
                    rows[index, position * DIM : (position + 1) * DIM] = self._between(
                        self.history[-lag], gray, lag
                    )
            self.history.append(gray)
            del self.history[: -max(self.lags)]
        return rows.astype(np.float16)

    def _between(
        self, before: np.ndarray, after: np.ndarray, lag: int = 1
    ) -> np.ndarray:
        """Return the motion features from a frame to one `lag` frames later."""
        import cv2

        flow = cv2.calcOpticalFlowFarneback(  # type: ignore[call-overload]
            before, after, None, 0.5, 3, 15, ITERATIONS, 5, 1.2, 0
        )
        # In pixels per second, whatever the rate the frames were read at.
        flow *= self.rate / lag
        camera = np.median(flow.reshape(-1, 2), axis=0)
        own = flow - camera
        speed = np.linalg.norm(own, axis=2)

        values: list[float] = []
        for columns in np.array_split(np.arange(WIDTH), BANDS):
            band_speed = speed[:, columns]
            band_flow = own[:, columns]
            values += [
                float(np.log1p(band_speed.mean())),
                float(_signed_log(band_flow[..., 0].mean())),
                float(_signed_log(band_flow[..., 1].mean())),
                float((band_speed > MOVING).mean()),
            ]
        values.append(float(np.log1p(np.linalg.norm(camera))))
        change = np.abs(after.astype(np.float32) - before.astype(np.float32)).mean()
        values.append(float(np.log1p(change)))
        return np.array(values, dtype=np.float32)
