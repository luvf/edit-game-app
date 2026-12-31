"""What a media file holds -- length, picture height, frame rate -- cached.

Forecasting the render queue needs the length of every job's footage, and the
database keeps none: the rushes are only names. Probing them all on every
look at the queue would read dozens of files over the network, so each probe
is kept in a JSON file in the auto-edit cache, by path. A rush never changes
once filed, and an archive re-encoded in place keeps its length, so a cached
answer is trusted without going back to the file: the queue can be forecast
while the NAS is asleep.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from core.utils.autoedit import autoedit_paths

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

CACHE_NAME = "media_probes.json"
#: A file the network cannot hand over in this time is given up on, so that
#: one sleeping disk does not hold the whole forecast.
PROBE_TIMEOUT = 30

_lock = threading.Lock()


@dataclass(frozen=True)
class MediaInfo:
    """What a forecast needs to know of a file."""

    duration: float
    height: int | None = None
    fps: float | None = None


def _cache_path() -> Path:
    return autoedit_paths().root / CACHE_NAME


#: The cache as last read, with the file's modification time then: read
#: again only when another process wrote it.
_memo: tuple[float, dict[str, Any]] | None = None


def _load() -> dict[str, Any]:
    global _memo  # noqa: PLW0603
    path = _cache_path()
    try:
        mtime = path.stat().st_mtime
        if _memo is not None and _memo[0] == mtime:
            return dict(_memo[1])
        cache = dict(json.loads(path.read_text()))
    except (OSError, ValueError, TypeError):
        return {}
    _memo = (mtime, cache)
    return dict(cache)


def _save(cache: dict[str, Any]) -> None:
    path = _cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(f".{path.name}.part")
        partial.write_text(json.dumps(cache))
        partial.replace(path)
    except OSError:
        logger.warning("Could not save the media probe cache to %s", path)


def _fps(stream: dict[str, Any]) -> float | None:
    num, _, den = str(stream.get("avg_frame_rate") or "").partition("/")
    try:
        value = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return None
    return round(value, 3) if value > 0 else None


def _probe(path: Path) -> MediaInfo | None:
    """Ask ffprobe, None when the file cannot be read in time."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_entries",
                "format=duration:stream=codec_type,height,avg_frame_rate",
                str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT,
        )
        payload = json.loads(result.stdout)
        duration = float(payload["format"]["duration"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    video: dict[str, Any] = next(
        (s for s in payload.get("streams") or [] if s.get("codec_type") == "video"),
        {},
    )
    return MediaInfo(duration=duration, height=video.get("height"), fps=_fps(video))


def _entry(cache: dict[str, Any], path: Path) -> MediaInfo | None:
    entry = cache.get(str(path))
    if entry is None:
        return None
    try:
        return MediaInfo(**entry)
    except TypeError:
        return None


def cached_media_info(paths: list[Path]) -> list[MediaInfo | None]:
    """Return what the cache knows of each file, never looking at the file."""
    cache = _load()
    return [_entry(cache, path) for path in paths]


def media_info(paths: list[Path]) -> list[MediaInfo | None]:
    """Return what each file holds, from the cache or else from ffprobe.

    A file that cannot be probed gives None and is asked again next time.
    """
    with _lock:
        cache = _load()
        answers: list[MediaInfo | None] = []
        changed = False
        for path in paths:
            known = _entry(cache, path)
            if known is not None:
                answers.append(known)
                continue
            info = _probe(path)
            if info is not None:
                cache[str(path)] = asdict(info)
                changed = True
            answers.append(info)
        if changed:
            _save(cache)
        return answers
