"""Tests for the games guessed from a take's pictures, before its card exists."""

from __future__ import annotations

import io

import numpy as np
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from core.models.card import CardImport, GameProposal, SplitPreview, TakeAnalysis
from core.utils import analysis_lane, split_preview
from core.utils.analysis_lane import Lane
from game_autoedit import splitter
from game_autoedit.splitter import CLS, FRAME_HEIGHT, FRAME_WIDTH, encode_samples

pytestmark = pytest.mark.django_db


class FakeEncoder:
    def encode_frames(self, frames):
        # The mean brightness of each frame, spread over the embedding.
        return np.repeat(frames.mean(axis=(1, 2, 3))[:, None], CLS, axis=1)


class FakeSplitter:
    def probabilities(self, cls, motion):
        # Play wherever the picture is bright.
        return (cls[:, 0] > 100).astype(np.float32) * 0.9


def jpeg(level):
    picture = Image.new("RGB", (FRAME_WIDTH, FRAME_HEIGHT), (level,) * 3)
    out = io.BytesIO()
    picture.save(out, "JPEG")
    return SimpleUploadedFile("f.jpg", out.getvalue(), content_type="image/jpeg")


@pytest.fixture()
def lane(settings, tmp_path, monkeypatch):
    settings.UPLOAD_STAGING_DIR = str(tmp_path / "staging")
    model = tmp_path / "model.joblib"
    model.write_bytes(b"x")
    monkeypatch.setattr(splitter, "model_path", lambda: model)
    monkeypatch.setattr(
        splitter.Splitter, "load", staticmethod(lambda path: FakeSplitter())
    )
    monkeypatch.setattr(
        analysis_lane, "choose_device", lambda: __import__("torch").device("cpu")
    )
    monkeypatch.setattr(Lane, "encoder", lambda self, device: FakeEncoder())
    return Lane()


def send(api_client, preview_id, rows, level):
    return api_client.post(
        reverse("split-preview-frames", args=[preview_id]),
        {
            "rows": str(rows),
            "frames": [jpeg(level) for _ in range(2 * len(rows))],
        },
        format="multipart",
    )


def test_the_games_come_back_without_a_card(api_client, lane):
    # 20 minutes of a take: dark, then 10 bright minutes (samples 80-199), dark.
    n = 240
    response = api_client.post(
        reverse("split-preview-list"), {"samples": n}, format="json"
    )
    assert response.status_code == 201, response.json()
    preview_id = response.json()["id"]
    for first in range(0, n, 40):
        rows = list(range(first, first + 40))
        bright = 60 <= first < 180
        assert (
            send(api_client, preview_id, rows, 200 if bright else 20).status_code == 200
        )
    assert not CardImport.objects.exists()

    finished = api_client.post(reverse("split-preview-finish", args=[preview_id]))
    assert finished.json()["status"] == "waiting"
    lane.run_preview(split_preview.claim())

    data = api_client.get(reverse("split-preview-detail", args=[preview_id])).json()
    assert data["status"] == "done", data["error"]
    assert data["proposals"] == [{"start": 400.0, "end": 1000.0, "confidence": 0.9}]
    assert len(data["probabilities"]) == n
    assert not list((split_preview.preview_dir(SplitPreview.objects.get())).glob("*"))


def test_a_missing_sample_takes_the_one_before():
    pair = np.full((2, FRAME_HEIGHT, FRAME_WIDTH, 3), 50, np.uint8)

    samples = encode_samples([[pair, None, pair]], 3, FakeEncoder())

    assert samples.missing == 1
    assert samples.cls[1, 0] == samples.cls[0, 0] == 50


def test_pictures_out_of_the_take_are_refused(api_client, lane):
    preview = SplitPreview.objects.create(samples=10)

    assert send(api_client, preview.pk, [10], 20).status_code == 400
    response = api_client.post(
        reverse("split-preview-frames", args=[preview.pk]),
        {"rows": "[1]", "frames": [jpeg(20)]},
        format="multipart",
    )
    assert response.status_code == 400


def test_a_card_sent_takes_the_games_of_its_preview(api_client, lane, tournament):
    preview = SplitPreview.objects.create(
        samples=240,
        status=SplitPreview.Status.DONE,
        probabilities=[0.1] * 240,
        proposals=[{"start": 300.0, "end": 900.0, "confidence": 0.9}],
    )

    response = api_client.post(
        reverse("card-list"),
        {
            "tournament": tournament.pk,
            "name": "Samedi",
            "field_number": 3,
            "takes": [
                {
                    "take": "1167",
                    "files": ["GX011167.MP4"],
                    "day_number": 1,
                    "preview": str(preview.pk),
                }
            ],
        },
        format="json",
    )

    assert response.status_code == 201, response.json()
    take = CardImport.objects.get().takes.get()
    assert take.files == ["samedi/GX011167.MP4"]
    assert take.analysis.status == TakeAnalysis.Status.DONE
    assert len(take.analysis.probabilities) == 240
    assert list(GameProposal.objects.values_list("start", "end")) == [(300.0, 900.0)]


def test_a_preview_finished_after_the_card_gives_it_its_games(
    api_client, lane, tournament
):
    preview = SplitPreview.objects.create(samples=3, status=SplitPreview.Status.WAITING)
    card = CardImport.objects.create(tournament=tournament, name="x", folder="x")
    take = card.takes.create(take="1", files=["x/a.MP4"])
    preview.take = take
    preview.save()

    lane.run_preview(split_preview.claim())

    take.refresh_from_db()
    assert take.analysis.status == TakeAnalysis.Status.DONE
    assert take.analysis.missing == 3


def _video(tmp_path, codec):
    """A 3 s video, a keyframe a second, no B-frames, as a GoPro writes."""
    import subprocess

    path = tmp_path / f"{codec}.mp4"
    encoder = {"h264": ["libx264", "-bf", "0"], "hevc": ["libx265", "-tag:v", "hvc1"]}
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=30:duration=3",
            "-c:v",
            *encoder[codec],
            "-g",
            "30",
            "-pix_fmt",
            "yuv420p",
            *(["-x265-params", "bframes=0:log-level=error"] if codec == "hevc" else []),
            str(path),
        ],
        check=True,
    )
    return path


def _packets(path):
    import json
    import subprocess

    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=pts_time,pos,size,flags",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=True,
    ).stdout
    return json.loads(out)["packets"]


def _config(path, box):
    data = path.read_bytes()
    at = data.index(box.encode())
    size = int.from_bytes(data[at - 4 : at])
    return data[at + 4 : at - 4 + size]


@pytest.mark.parametrize(("codec", "box"), [("h264", "avcC"), ("hevc", "hvcC")])
def test_runs_decode_to_the_frames_the_lane_reads(tmp_path, codec, box):
    import base64

    from game_autoedit.splitter import read_pair

    path = _video(tmp_path, codec)
    packets = _packets(path)
    data = path.read_bytes()
    # The run at 1 s: its keyframe, then to a tenth after the frame after it.
    run = packets[30:35]
    assert "K" in run[0]["flags"]
    meta = {
        "codec": codec,
        "config": base64.b64encode(_config(path, box)).decode(),
        "samples": [{"row": 0, "sizes": [int(p["size"]) for p in run], "a": 1, "b": 4}],
    }
    raw = b"".join(data[int(p["pos"]) : int(p["pos"]) + int(p["size"])] for p in run)

    pair = split_preview.decode_runs(meta, raw)[0]

    expected = read_pair(path, 1.0)
    assert pair is not None
    assert np.abs(pair.astype(int) - expected.astype(int)).max() == 0


def test_a_preview_can_be_given_to_a_take_already_sent(api_client, lane, tournament):
    card = CardImport.objects.create(tournament=tournament, name="x", folder="x")
    take = card.takes.create(take="1", files=["x_a.MP4"])
    old = SplitPreview.objects.create(samples=3, take=take)
    fresh = SplitPreview.objects.create(
        samples=240,
        status=SplitPreview.Status.DONE,
        probabilities=[0.1] * 240,
        proposals=[{"start": 300.0, "end": 900.0, "confidence": 0.9}],
    )

    response = api_client.post(
        reverse("split-preview-attach", args=[fresh.pk]),
        {"take": take.pk},
        format="json",
    )

    assert response.status_code == 200, response.json()
    old.refresh_from_db()
    assert old.take is None
    take.refresh_from_db()
    assert take.preview == fresh
    assert take.analysis.status == TakeAnalysis.Status.DONE
    assert list(GameProposal.objects.values_list("start", "end")) == [(300.0, 900.0)]


def test_a_game_to_the_end_of_its_take_ends_with_it(api_client, lane, tournament):
    card = CardImport.objects.create(tournament=tournament, name="x", folder="x")
    take = card.takes.create(take="1", files=["x_a.MP4"], file_durations=[897.3])
    preview = SplitPreview.objects.create(
        samples=180,
        status=SplitPreview.Status.DONE,
        probabilities=[0.9] * 180,
        proposals=[{"start": 300.0, "end": 900.0, "confidence": 0.9}],
    )

    split_preview.attach(preview, take)

    assert list(take.proposals.values_list("end", flat=True)) == [897.3]
