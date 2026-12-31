"""Tests for rush fingerprints and what ffprobe reads in a rush."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from core.models.disk_check import TournamentFile
from core.utils import rush_fingerprint
from core.utils.disk_check import run_disk_check
from core.utils.rush_fingerprint import (
    EDGE_SIZE,
    describe,
    duplicate_groups,
    fingerprint,
    is_rush_path,
    parse_probe,
)

#: What ffprobe gave for a real GoPro rush, GX011167.MP4.
GOPRO_PROBE = {
    "format": {
        "duration": "534.549333",
        "bit_rate": "59976265",
        "tags": {
            "creation_time": "2026-09-04T19:38:06.000000Z",
            "location": "+51.0642+013.7226/",
            "firmware": "H21.01.01.62.00",
        },
    },
    "streams": [
        {
            "codec_type": "video",
            "codec_name": "hevc",
            "codec_tag_string": "hvc1",
            "width": 1920,
            "height": 1080,
            "avg_frame_rate": "60000/1001",
            "bit_rate": "59708276",
            "nb_frames": "32040",
            "pix_fmt": "yuvj420p",
            "color_transfer": "bt709",
            "tags": {"timecode": "19:36:55:40"},
        },
        {
            "codec_type": "audio",
            "codec_name": "aac",
            "codec_tag_string": "mp4a",
            "sample_rate": "48000",
            "channels": 2,
        },
        {"codec_type": "data", "codec_tag_string": "tmcd"},
        {"codec_type": "data", "codec_tag_string": "gpmd"},
    ],
}


def test_parse_probe_reads_a_gopro_rush():
    fields = parse_probe(GOPRO_PROBE)

    assert fields == {
        "duration": 534.549333,
        "frames": 32040,
        "video_codec": "hevc",
        "width": 1920,
        "height": 1080,
        "frame_rate": "60000/1001",
        "video_bitrate": 59708276,
        "audio_codec": "aac",
        "audio_rate": 48000,
        "audio_channels": 2,
        "recorded_at": datetime(2026, 9, 4, 19, 38, 6, tzinfo=UTC),
        "timecode": "19:36:55:40",
        "firmware": "H21.01.01.62.00",
        "latitude": 51.0642,
        "longitude": 13.7226,
        "media_summary": "yuvj420p bt709 pistes hvc1+mp4a+tmcd+gpmd",
    }


def test_parse_probe_without_gps_or_audio():
    fields = parse_probe({"format": {"duration": "3"}, "streams": []})

    assert fields["latitude"] is None
    assert fields["audio_codec"] == ""
    assert fields["recorded_at"] is None


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/t/x/rushs/GX011167.MP4", True),
        ("/t/x/rushs/C0001.mov", True),
        ("/t/x/rushs/.upload/GX011167.MP4.part", False),
        ("/t/x/rushs/samedi-t3/GX011167.MP4", True),
        ("/t/x/rushs/.upload/GX011167.MP4", False),
        ("/t/x/rushs/a/b/GX011167.MP4", False),
        ("/t/x/rushs/notes.txt", False),
        ("/t/x/archive/a.mp4", False),
    ],
)
def test_is_rush_path(path, expected):
    assert is_rush_path(path) is expected


def test_fingerprint_hashes_both_ends(tmp_path):
    data = b"a" * EDGE_SIZE + b"middle" + b"z" * EDGE_SIZE
    path = tmp_path / "f.MP4"
    path.write_bytes(data)

    found = fingerprint(path)

    assert found.size == len(data)
    assert found.head_sha256 == hashlib.sha256(b"a" * EDGE_SIZE).hexdigest()
    assert found.tail_sha256 == hashlib.sha256(b"z" * EDGE_SIZE).hexdigest()


@pytest.fixture()
def probed(monkeypatch):
    """Let ffprobe read every rush as GX011167.MP4; return the fake."""

    def fake(path):
        return parse_probe(GOPRO_PROBE)

    monkeypatch.setattr(rush_fingerprint, "probe", fake)
    return fake


def make_rush(tournament, name, data):
    path = tournament.media_path / "rushs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return TournamentFile.objects.create(
        tournament=tournament, path=str(path), size=len(data), seen_at=timezone.now()
    )


def test_describe_fills_the_record(tournament, probed):
    record = describe(make_rush(tournament, "GX011167.MP4", b"abc"))

    record.refresh_from_db()
    assert record.head_sha256 == hashlib.sha256(b"abc").hexdigest()
    assert record.duration == 534.549333
    assert (record.take, record.chapter) == (1167, "01")
    assert record.describe_error == ""


def test_describe_keeps_the_reason_it_failed(tournament, monkeypatch):
    def broken(path):
        raise OSError("ffprobe n'a pas pu lire")

    monkeypatch.setattr(rush_fingerprint, "probe", broken)

    record = describe(make_rush(tournament, "GX011167.MP4", b"abc"))

    assert record.fingerprinted_at is None
    assert "ffprobe" in record.describe_error


def test_copies_are_grouped_as_duplicates(tournament, probed):
    first = describe(make_rush(tournament, "GX011167.MP4", b"same"))
    copy = describe(make_rush(tournament, "RENAMED.MP4", b"same"))
    describe(make_rush(tournament, "GX021167.MP4", b"other"))

    groups = duplicate_groups()

    assert [[r.pk for r in group] for group in groups] == [[first.pk, copy.pk]] or [
        [r.pk for r in group] for group in groups
    ] == [[copy.pk, first.pk]]


def test_the_command_reads_the_new_rushes(tournament, probed):
    make_rush(tournament, "GX011167.MP4", b"abc")
    out = StringIO()

    call_command("describe_rushes", stdout=out)

    assert "1/1 rushes read, 0 failed" in out.getvalue()
    assert TournamentFile.objects.get().head_sha256


def test_the_command_confirms_duplicates_with_a_full_hash(tournament, probed):
    describe(make_rush(tournament, "GX011167.MP4", b"same"))
    describe(make_rush(tournament, "RENAMED.MP4", b"same"))
    out = StringIO()

    call_command("describe_rushes", "--confirm", stdout=out)

    assert "contents identical" in out.getvalue()


def test_the_disk_check_reads_new_rushes_and_forgets_resized_ones(tournament, probed):
    record = make_rush(tournament, "GX011167.MP4", b"abc")
    run_disk_check("command")
    record.refresh_from_db()
    assert record.head_sha256

    (tournament.media_path / "rushs" / "GX011167.MP4").write_bytes(b"longer")
    run_disk_check("command")

    record.refresh_from_db()
    assert record.size == 6
    assert record.head_sha256 == hashlib.sha256(b"longer").hexdigest()
