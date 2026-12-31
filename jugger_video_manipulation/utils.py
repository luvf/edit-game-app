"""Utils."""

from pathlib import Path

import moviepy.editor as mpy  # type: ignore[import-untyped]
from PIL import Image


def get_frame(video_file: Path, tc: float) -> Image.Image:
    """Get frame associated with the timecode.

    Args:
        video_file: path to video file
        tc: timecode in range 0-1
    Returns:
        pillow image object of the corresponding frame
    """
    vid = mpy.VideoFileClip(video_file)
    return _frame(vid, vid.duration * tc)


def get_frame_at(video_file: Path, seconds: float) -> Image.Image:
    """Get the frame shown at `seconds` into the video.

    Args:
        video_file: path to video file
        seconds: position in the video, clamped to its duration
    Returns:
        pillow image object of the corresponding frame, 1920 pixels wide
    """
    vid = mpy.VideoFileClip(video_file)
    return _frame(vid, min(max(seconds, 0.0), vid.duration))


def _frame(vid: mpy.VideoFileClip, seconds: float) -> Image.Image:
    """Return the frame at `seconds`, resized to 1920 pixels wide."""
    image = Image.fromarray(vid.get_frame(seconds))
    return image.resize((1920, int(1920 * (image.height / image.width))))


def get_ms_time(seconds: str | int | float) -> str:
    """Convert seconds to mm:ss format."""
    sec = int(float(seconds))
    minutes = sec // 60
    return str(minutes).zfill(2) + ":" + str(sec % 60).zfill(2)
