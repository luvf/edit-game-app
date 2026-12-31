"""Tests for rush uploads: chunks on the local disk, then the copy in place."""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import pytest
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from core.models.disk_check import RushUpload, TournamentFile
from core.utils import rush_upload
from core.utils.rush_fingerprint import EDGE_SIZE, fingerprint
from core.utils.rush_upload import (
    drop_stale_uploads,
    resume_transfers,
    transfer_upload,
)

PROBED = {
    "duration": 12.5,
    "frames": 750,
    "video_codec": "hevc",
    "width": 1920,
    "height": 1080,
    "frame_rate": "60000/1001",
    "video_bitrate": 60_000_000,
    "audio_codec": "aac",
    "audio_rate": 48000,
    "audio_channels": 2,
    "recorded_at": None,
    "timecode": "19:36:55:40",
    "firmware": "H21.01.01.62.00",
    "latitude": 51.0642,
    "longitude": 13.7226,
    "media_summary": "yuvj420p bt709",
}


@pytest.fixture(autouse=True)
def _readable(monkeypatch):
    """Let ffprobe read every upload as 12.5 s of GoPro video."""
    monkeypatch.setattr(rush_upload, "probe", lambda path: dict(PROBED))


def upload(
    api_client, tournament, name, data: bytes, offset=0, total=None, checksum=None
):
    url = reverse("tournament-upload-rush", args=[tournament.pk])
    query = f"?name={name}&offset={offset}&total={total or len(data)}"
    headers = {"HTTP_X_CHUNK_SHA256": checksum} if checksum else {}
    return api_client.generic(
        "POST", url + query, data, content_type="application/octet-stream", **headers
    )


def status_of(api_client, tournament, name):
    return api_client.get(
        reverse("tournament-upload-rush", args=[tournament.pk]), {"name": name}
    ).json()


def rush_path(tournament, name) -> Path:
    return Path(tournament.media_path) / "rushs" / name


class TestReceiving:
    def test_chunks_are_received_on_the_staging_disk(
        self, api_client, tournament, settings
    ):
        first = upload(api_client, tournament, "GX010042.MP4", b"abc", total=6)

        assert first.json() == {"name": "GX010042.MP4", "received": 3, "done": False}
        staging = Path(settings.UPLOAD_STAGING_DIR) / str(tournament.pk)
        assert (staging / "GX010042.MP4.part").read_bytes() == b"abc"
        assert not rush_path(tournament, "GX010042.MP4").exists()

    def test_the_last_chunk_hands_the_file_to_the_copy(self, api_client, tournament):
        upload(api_client, tournament, "GX010042.MP4", b"abc", total=6)

        last = upload(api_client, tournament, "GX010042.MP4", b"def", 3, 6)

        assert last.json()["done"] is True
        assert last.json()["duration"] == 12.5
        received = RushUpload.objects.get(name="GX010042.MP4")
        assert received.status == RushUpload.Status.RECEIVED
        assert received.head_sha256 == hashlib.sha256(b"abcdef").hexdigest()

    def test_a_chunk_out_of_place_tells_where_to_resume(self, api_client, tournament):
        upload(api_client, tournament, "C0001.MP4", b"abc", total=6)

        response = upload(api_client, tournament, "C0001.MP4", b"def", 0, 6)

        assert response.status_code == 409
        assert response.json()["received"] == 3
        assert status_of(api_client, tournament, "C0001.MP4") == {
            "name": "C0001.MP4",
            "received": 3,
            "exists": False,
            "part_tail_sha256": hashlib.sha256(b"abc").hexdigest(),
            "part_tail_size": 3,
        }

    def test_a_damaged_chunk_is_refused_and_not_written(self, api_client, tournament):
        response = upload(
            api_client, tournament, "C0005.MP4", b"abc", total=6, checksum="00" * 32
        )

        assert response.status_code == 422
        assert status_of(api_client, tournament, "C0005.MP4")["received"] == 0

    def test_a_chunk_with_its_checksum_is_written(self, api_client, tournament):
        response = upload(
            api_client,
            tournament,
            "C0006.MP4",
            b"abc",
            total=6,
            checksum=hashlib.sha256(b"abc").hexdigest(),
        )

        assert response.json()["received"] == 3

    def test_an_unreadable_file_is_dropped(self, api_client, tournament, monkeypatch):
        def unreadable(path):
            raise OSError("illisible")

        monkeypatch.setattr(rush_upload, "probe", unreadable)

        response = upload(api_client, tournament, "C0007.MP4", b"abc")

        assert response.status_code == 422
        assert RushUpload.objects.get(name="C0007.MP4").status == "failed"
        assert not list(rush_upload.staging_dir(tournament).iterdir())

    def test_a_recorded_rush_is_never_replaced(self, api_client, tournament):
        target = rush_path(tournament, "C0001.MP4")
        target.write_bytes(b"original")
        TournamentFile.objects.create(
            tournament=tournament, path=str(target), size=8, seen_at=timezone.now()
        )

        response = upload(api_client, tournament, "C0001.MP4", b"new")

        assert response.status_code == 400
        assert target.read_bytes() == b"original"

    @pytest.mark.parametrize("name", [".upload", "..", ""])
    def test_bad_names_are_refused(self, api_client, tournament, name):
        assert upload(api_client, tournament, name, b"x").status_code == 400

    @pytest.mark.parametrize("name", ["../../evil.MP4", "a/b/c.MP4", "card/.x.MP4"])
    def test_paths_out_of_one_card_folder_are_refused(
        self, api_client, tournament, name
    ):
        assert upload(api_client, tournament, name, b"x").status_code == 400

    def test_cancel_drops_the_partial_file(self, api_client, tournament):
        upload(api_client, tournament, "C0002.MP4", b"abc", total=6)
        url = reverse("tournament-upload-rush", args=[tournament.pk])

        api_client.delete(url + "?name=C0002.MP4")

        assert status_of(api_client, tournament, "C0002.MP4")["received"] == 0
        assert not RushUpload.objects.exists()


class TestTransfer:
    def received(self, api_client, tournament, name="GX010042.MP4", data=b"abcdef"):
        upload(api_client, tournament, name, data)
        return RushUpload.objects.get(name=name)

    def test_the_copy_puts_the_rush_in_place_and_records_it(
        self, api_client, tournament
    ):
        received = self.received(api_client, tournament)

        transfer_upload(received.pk)

        target = rush_path(tournament, "GX010042.MP4")
        assert target.read_bytes() == b"abcdef"
        record = TournamentFile.objects.get(path=str(target))
        assert record.full_sha256 == hashlib.sha256(b"abcdef").hexdigest()
        assert record.head_sha256 == received.head_sha256
        assert record.duration == 12.5
        assert record.firmware == "H21.01.01.62.00"
        assert (record.take, record.chapter) == (42, "01")
        received.refresh_from_db()
        assert received.status == RushUpload.Status.DONE
        assert not Path(received.staging_path).exists()

    def test_the_same_rush_already_in_the_folder_is_not_a_failure(
        self, api_client, tournament
    ):
        received = self.received(api_client, tournament)
        target = rush_path(tournament, "GX010042.MP4")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"abcdef")

        transfer_upload(received.pk)

        received.refresh_from_db()
        assert received.status == RushUpload.Status.DONE
        assert not Path(received.staging_path).exists()
        assert TournamentFile.objects.filter(path=str(target)).exists()

    def test_another_rush_of_that_name_is_still_refused(self, api_client, tournament):
        received = self.received(api_client, tournament)
        target = rush_path(tournament, "GX010042.MP4")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"other content")

        transfer_upload(received.pk)

        received.refresh_from_db()
        assert received.status == RushUpload.Status.FAILED
        assert target.read_bytes() == b"other content"

    def test_a_copy_to_another_drive_is_checked_before_it_counts(
        self, api_client, tournament, monkeypatch
    ):
        received = self.received(api_client, tournament)
        monkeypatch.setattr(rush_upload, "_same_device", lambda *args: False)

        transfer_upload(received.pk)

        assert rush_path(tournament, "GX010042.MP4").read_bytes() == b"abcdef"
        assert not Path(received.staging_path).exists()
        leftovers = [p.name for p in rush_path(tournament, "x").parent.iterdir()]
        assert leftovers == ["GX010042.MP4"]

    def test_a_bad_copy_fails_and_keeps_the_received_file(
        self, api_client, tournament, monkeypatch
    ):
        received = self.received(api_client, tournament)
        monkeypatch.setattr(rush_upload, "_same_device", lambda *args: False)
        real = rush_upload._copy_hashing

        def damaging(source, target):
            digest = real(source, target)
            target.write_bytes(b"XXXXXX")
            return digest

        monkeypatch.setattr(rush_upload, "_copy_hashing", damaging)

        transfer_upload(received.pk)

        received.refresh_from_db()
        assert received.status == RushUpload.Status.FAILED
        assert "does not match" in received.error
        assert Path(received.staging_path).exists()
        assert not rush_path(tournament, "GX010042.MP4").exists()

    def test_retry_puts_a_failed_upload_back_to_the_copy(self, api_client, tournament):
        received = self.received(api_client, tournament)
        received.status = RushUpload.Status.FAILED
        received.save()

        response = api_client.post(
            reverse("tournament-upload-retry", args=[tournament.pk])
            + "?name=GX010042.MP4"
        )

        assert response.status_code == 200
        received.refresh_from_db()
        assert received.status == RushUpload.Status.RECEIVED

    def test_a_restart_resumes_the_copies_under_way(self, api_client, tournament):
        received = self.received(api_client, tournament)
        received.status = RushUpload.Status.TRANSFERRING
        received.save()

        assert resume_transfers() == [received.pk]

        assert rush_path(tournament, "GX010042.MP4").exists()

    def test_a_game_cannot_be_encoded_while_a_rush_is_coming(
        self, api_client, tournament
    ):
        self.received(api_client, tournament, name="GX010042.MP4")
        game = baker.make("core.Game", tournament=tournament, files=["GX010042.MP4"])

        with pytest.raises(ValueError, match="being copied"):
            game.enqueue_proxy_render("low")

    def test_a_rush_on_its_way_counts_as_existing(self, api_client, tournament):
        self.received(api_client, tournament)

        assert status_of(api_client, tournament, "GX010042.MP4")["exists"] is True


class TestLookup:
    def lookup(self, api_client, tournament, name, data: bytes | None = None):
        params = {"name": name}
        if data is not None:
            params |= {
                "size": len(data),
                "head": hashlib.sha256(data[:EDGE_SIZE]).hexdigest(),
                "tail": hashlib.sha256(data[-EDGE_SIZE:]).hexdigest(),
            }
        return api_client.get(
            reverse("tournament-rush-lookup", args=[tournament.pk]), params
        ).json()

    def record(self, tournament, name, data: bytes) -> TournamentFile:
        path = rush_path(tournament, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        found = fingerprint(path)
        return TournamentFile.objects.create(
            tournament=tournament,
            path=str(path),
            size=found.size,
            seen_at=timezone.now(),
            head_sha256=found.head_sha256,
            tail_sha256=found.tail_sha256,
        )

    def test_same_name_same_content(self, api_client, tournament):
        self.record(tournament, "C0001.MP4", b"abc")

        found = self.lookup(api_client, tournament, "C0001.MP4", b"abc")

        assert found["same_name"] == {"status": "recorded", "same_content": True}

    def test_same_name_other_content(self, api_client, tournament):
        self.record(tournament, "C0001.MP4", b"abc")

        found = self.lookup(api_client, tournament, "C0001.MP4", b"xyz")

        assert found["same_name"]["same_content"] is False

    def test_same_content_under_another_name_and_tournament(
        self, api_client, tournament
    ):
        other = baker.make(
            "core.Tournament",
            name="Autre",
            tournament_dir="autre",
        )
        self.record(other, "GX011167.MP4", b"abc")

        found = self.lookup(api_client, tournament, "RENAMED.MP4", b"abc")

        assert found["same_name"] is None
        assert found["matches"] == [
            {
                "tournament_pk": other.pk,
                "tournament": "Autre",
                "name": "GX011167.MP4",
                "same_tournament": False,
            }
        ]

    def test_a_rush_gone_from_the_disk_is_forgotten(self, api_client, tournament):
        record = self.record(tournament, "C0001.MP4", b"abc")
        copy = self.record(tournament, "C0002.MP4", b"abc")
        Path(record.path).unlink()
        Path(copy.path).unlink()

        found = self.lookup(api_client, tournament, "C0001.MP4", b"abc")

        # Deleted by hand: neither is offered, the file is sent again.
        assert found["same_name"] is None
        assert found["matches"] == []
        assert not TournamentFile.objects.filter(pk=record.pk).exists()

    def test_a_rush_on_the_disk_the_database_lost_is_found(
        self, api_client, tournament
    ):
        path = rush_path(tournament, "C0001.MP4")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"abc")

        found = self.lookup(api_client, tournament, "C0001.MP4", b"abc")

        assert found["same_name"] == {"status": "recorded", "same_content": True}
        assert TournamentFile.objects.filter(path=str(path)).exists()
        assert status_of(api_client, tournament, "C0001.MP4")["exists"] is True

    def test_a_file_received_half_way_is_to_resume(self, api_client, tournament):
        upload(api_client, tournament, "C0001.MP4", b"ab", total=4)

        found = self.lookup(api_client, tournament, "C0001.MP4", b"abcd")

        assert found["same_name"] == {"status": "partial", "same_content": None}

    def test_nothing_known(self, api_client, tournament):
        found = self.lookup(api_client, tournament, "C0009.MP4", b"abc")

        assert found == {"name": "C0009.MP4", "same_name": None, "matches": []}


class TestCardFolder:
    """A card unloaded whole goes to its own folder of the rushes."""

    def test_a_rush_lands_in_its_card_folder(self, api_client, tournament):
        upload(api_client, tournament, "samedi-t3/GX010042.MP4", b"abcdef")
        received = RushUpload.objects.get()

        transfer_upload(received.pk)

        target = rush_path(tournament, "samedi-t3/GX010042.MP4")
        assert target.read_bytes() == b"abcdef"
        record = TournamentFile.objects.get(path=str(target))
        assert (record.take, record.chapter) == (42, "01")

    def test_two_cameras_files_of_one_name_live_side_by_side(
        self, api_client, tournament
    ):
        for card, data in (("carte-a", b"aaa"), ("carte-b", b"bbb")):
            upload(api_client, tournament, f"{card}/GX010042.MP4", data)
            transfer_upload(RushUpload.objects.get(name=f"{card}/GX010042.MP4").pk)

        assert rush_path(tournament, "carte-a/GX010042.MP4").read_bytes() == b"aaa"
        assert rush_path(tournament, "carte-b/GX010042.MP4").read_bytes() == b"bbb"

    def test_a_card_rush_is_listed_and_usable_by_a_game(self, api_client, tournament):
        upload(api_client, tournament, "carte-a/GX010042.MP4", b"abc")
        transfer_upload(RushUpload.objects.get().pk)
        game = baker.make("core.Game", tournament=tournament, files=["GH010001.MP4"])

        response = api_client.post(
            reverse("game-set-sources", args=[game.pk]),
            {"files": ["carte-a/GX010042.MP4"]},
            format="json",
        )
        files = api_client.get(reverse("game-files", args=[game.pk])).json()

        assert response.status_code == 200
        assert files["rushes"][0]["name"] == "carte-a/GX010042.MP4"
        assert files["rushes"][0]["on_disk"] is True
        assert files["rushes"][0]["url"].endswith("/rushs/carte-a/GX010042.MP4")

    def test_a_stale_part_in_a_card_folder_is_dropped(self, api_client, tournament):
        upload(api_client, tournament, "carte-a/OLD.MP4", b"abc", total=6)
        part = rush_upload.staging_dir(tournament) / "carte-a" / "OLD.MP4.part"
        week_ago = time.time() - 8 * 24 * 3600
        os.utime(part, (week_ago, week_ago))

        assert drop_stale_uploads() == [part]
        assert not RushUpload.objects.exists()


class TestStaleUploads:
    def test_parts_untouched_for_a_week_are_dropped(self, api_client, tournament):
        upload(api_client, tournament, "OLD.MP4", b"abc", total=6)
        upload(api_client, tournament, "NEW.MP4", b"abc", total=6)
        staging = rush_upload.staging_dir(tournament)
        week_ago = time.time() - 8 * 24 * 3600
        os.utime(staging / "OLD.MP4.part", (week_ago, week_ago))

        dropped = drop_stale_uploads()

        assert dropped == [staging / "OLD.MP4.part"]
        assert (staging / "NEW.MP4.part").exists()
        assert list(RushUpload.objects.values_list("name", flat=True)) == ["NEW.MP4"]


def test_one_chunk_sent_twice_at_once_is_written_once(tmp_path):
    """A retry while the first request runs, or two tabs sending one file."""
    from concurrent.futures import ThreadPoolExecutor

    from core.utils.rush_upload import UploadOffsetError, _append_chunk

    size = 1 << 20
    chunks = [bytes([n]) * size for n in range(4)]
    total = size * len(chunks)
    part = tmp_path / "GX011167.MP4.part"

    def send(index: int) -> str:
        try:
            _append_chunk(part, index * size, total, chunks[index])
        except UploadOffsetError:
            return "refused"
        return "written"

    with ThreadPoolExecutor(max_workers=8) as pool:
        for index in range(len(chunks)):
            results = list(pool.map(send, [index] * 8))
            assert results.count("written") == 1, results

    assert part.read_bytes() == b"".join(chunks)
