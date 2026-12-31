"""What a rush is: its fingerprint, and what ffprobe reads in it.

A GoPro file is `ftyp | mdat (the pictures and sound) | moov (the index)`.
The index, about half a megabyte at the end, holds the dates, the timecode,
the firmware, the GPS and the size of every frame. So:

- the **last MB** is the index and the last pictures: what ffprobe reads;
- the **first MB** is pictures only, sensor noise included: it does not
  depend on the index at all.

Their SHA-256, with the size, tell two copies of one file from two takes
for the price of 2 MB of reading. The full SHA-256 settles a duplicate
before anything is deleted, and comes for free when an upload is copied.

Byte fingerprints only make sense for camera files, copied as they are:
an ffmpeg encode differs from one run to the next (driver, version, tags).
This module is only used for rushes for now.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from jugger_video_manipulation.rush_names import gopro_name

if TYPE_CHECKING:
    from collections.abc import Iterable

    from core.models.disk_check import TournamentFile

#: How much of each end is fingerprinted.
EDGE_SIZE = 1024 * 1024
#: Read size for a full hash.
READ_SIZE = 8 * 1024 * 1024
#: A file the NAS cannot hand over in this time is left for the next pass.
PROBE_TIMEOUT = 60
#: The camera files: what is fingerprinted in a rush folder.
RUSH_SUFFIXES = frozenset({".mp4", ".mov"})

_LOCATION = re.compile(r"^(?P<lat>[+-]\d+(?:\.\d+)?)(?P<lon>[+-]\d+(?:\.\d+)?)")


def is_rush_path(path: str) -> bool:
    """Tell whether a recorded path is a camera file of a rush folder.

    Of the folder itself, or of one sub-folder of it: a card unloaded whole.
    """
    parts = PurePath(path).parts
    if not parts or parts[-1].startswith("."):
        return False
    if PurePath(path).suffix.lower() not in RUSH_SUFFIXES:
        return False
    if len(parts) >= 2 and parts[-2] == "rushs":  # noqa: PLR2004
        return True
    return (
        len(parts) >= 3  # noqa: PLR2004
        and parts[-3] == "rushs"
        and not parts[-2].startswith(".")
    )


@dataclass(frozen=True)
class Fingerprint:
    """The size and the hash of each end of a file."""

    size: int
    head_sha256: str
    tail_sha256: str


def fingerprint(path: Path) -> Fingerprint:
    """Read the first and last MB of a file and hash them."""
    with path.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        stream.seek(0)
        head = stream.read(EDGE_SIZE)
        stream.seek(max(size - EDGE_SIZE, 0))
        tail = stream.read(EDGE_SIZE)
    return Fingerprint(
        size=size,
        head_sha256=hashlib.sha256(head).hexdigest(),
        tail_sha256=hashlib.sha256(tail).hexdigest(),
    )


def full_sha256(path: Path) -> str:
    """Hash a whole file: reads all of it."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(READ_SIZE):
            digest.update(block)
    return digest.hexdigest()


def _number(value: Any, kind: type[int] | type[float] = int) -> Any:
    try:
        return kind(value)
    except (TypeError, ValueError):
        return None


def _recorded_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_probe(payload: dict[str, Any]) -> dict[str, Any]:
    """Turn ffprobe's JSON into the fields of a TournamentFile."""
    fmt = payload.get("format") or {}
    tags = fmt.get("tags") or {}
    streams = payload.get("streams") or []
    video: dict[str, Any] = next(
        (s for s in streams if s.get("codec_type") == "video"), {}
    )
    audio: dict[str, Any] = next(
        (s for s in streams if s.get("codec_type") == "audio"), {}
    )
    location = _LOCATION.match(tags.get("location") or "")
    tracks = "+".join(s.get("codec_tag_string") or "?" for s in streams)
    summary = " ".join(
        part
        for part in (
            video.get("pix_fmt"),
            video.get("color_transfer"),
            f"pistes {tracks}" if tracks else "",
        )
        if part
    )
    return {
        "duration": _number(fmt.get("duration"), float),
        "frames": _number(video.get("nb_frames")),
        "video_codec": video.get("codec_name") or "",
        "width": _number(video.get("width")),
        "height": _number(video.get("height")),
        "frame_rate": video.get("avg_frame_rate") or "",
        "video_bitrate": _number(video.get("bit_rate")),
        "audio_codec": audio.get("codec_name") or "",
        "audio_rate": _number(audio.get("sample_rate")),
        "audio_channels": _number(audio.get("channels")),
        "recorded_at": _recorded_at(tags.get("creation_time")),
        "timecode": (video.get("tags") or {}).get("timecode") or "",
        "firmware": tags.get("firmware") or "",
        "latitude": float(location["lat"]) if location else None,
        "longitude": float(location["lon"]) if location else None,
        "media_summary": summary[:200],
    }


def probe(path: Path) -> dict[str, Any]:
    """Ask ffprobe what a file holds. Raises OSError when it cannot read it."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration,bit_rate:format_tags"
                ":stream=codec_type,codec_name,codec_tag_string,width,height,"
                "avg_frame_rate,bit_rate,nb_frames,sample_rate,channels,pix_fmt,"
                "color_transfer:stream_tags=timecode",
                "-of",
                "json",
                str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT,
        )
        payload = json.loads(result.stdout)
    except (subprocess.SubprocessError, ValueError) as exc:
        raise OSError(f"ffprobe could not read {path.name}") from exc
    fields = parse_probe(payload)
    if fields["duration"] is None:
        raise OSError(f"ffprobe finds no duration in {path.name}")
    return fields


def name_fields(path: Path) -> dict[str, Any]:
    """Return the take and chapter a GoPro name gives, empty for another name."""
    parsed = gopro_name(path.name)
    if parsed is None:
        return {"take": None, "chapter": ""}
    return {"take": parsed.video, "chapter": parsed.chapter}


def describe(record: TournamentFile, *, full: bool = False) -> TournamentFile:
    """Fingerprint and probe a recorded rush, and save what was found.

    A file that cannot be read keeps the reason in `describe_error` and is
    tried again on the next pass. `full` also hashes the whole file.
    """
    path = Path(record.path)
    now = timezone.now()
    try:
        found = fingerprint(path)
        fields = probe(path)
        whole = full_sha256(path) if full else record.full_sha256
    except OSError as exc:
        record.describe_error = str(exc)[:300]
        record.save(update_fields=["describe_error"])
        return record
    if found.size != record.size:
        # Changed since the disk check saw it: what was known is stale.
        record.forget_description()
        record.size = found.size
        whole = full_sha256(path) if full else ""
    record.head_sha256 = found.head_sha256
    record.tail_sha256 = found.tail_sha256
    record.full_sha256 = whole
    record.fingerprinted_at = now
    for name, value in {**fields, **name_fields(path)}.items():
        setattr(record, name, value)
    record.probed_at = now
    record.describe_error = ""
    record.save()
    return record


def undescribed_rushes(
    tournaments: Iterable[int] | None = None,
) -> list[TournamentFile]:
    """Return the recorded rushes not fingerprinted yet, oldest first."""
    from core.models.disk_check import TournamentFile

    rows = TournamentFile.objects.filter(
        path__contains="/rushs/", fingerprinted_at__isnull=True
    ).order_by("pk")
    if tournaments is not None:
        rows = rows.filter(tournament__in=list(tournaments))
    return [row for row in rows if is_rush_path(row.path)]


def matches(
    size: int, head_sha256: str, tail_sha256: str, *, exclude_path: str = ""
) -> list[TournamentFile]:
    """Return the recorded rushes with this exact fingerprint."""
    from core.models.disk_check import TournamentFile

    return list(
        TournamentFile.objects.filter(
            size=size, head_sha256=head_sha256, tail_sha256=tail_sha256
        )
        .exclude(path=exclude_path)
        .select_related("tournament")
    )


def duplicate_groups() -> list[list[TournamentFile]]:
    """Return the rushes recorded more than once, grouped by fingerprint."""
    from django.db.models import Count

    from core.models.disk_check import TournamentFile

    keys = (
        TournamentFile.objects.exclude(head_sha256="")
        .values("size", "head_sha256", "tail_sha256")
        .annotate(copies=Count("pk"))
        .filter(copies__gt=1)
    )
    return [
        list(
            TournamentFile.objects.filter(
                size=key["size"],
                head_sha256=key["head_sha256"],
                tail_sha256=key["tail_sha256"],
            )
            .select_related("tournament")
            .order_by("path")
        )
        for key in keys
    ]
