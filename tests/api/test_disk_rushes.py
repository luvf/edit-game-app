"""Tests for importing rushes put in the rush folder by hand, as a card."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from django.urls import reverse
from model_bakery import baker

from core.models.card import CardImport, CardTake
from core.utils import disk_rushes, rush_fingerprint
from core.utils.analysis_lane import enqueue_ready_takes

PROBED = {
    "duration": 534.5,
    "recorded_at": datetime(2026, 9, 26, 9, 30, tzinfo=UTC),
}


@pytest.fixture()
def rushes(tournament, monkeypatch):
    monkeypatch.setattr(rush_fingerprint, "probe", lambda path: dict(PROBED))
    folder = tournament.media_path / "rushs"
    for name in [
        "GX011167.MP4",
        "GX021167.MP4",
        "terrain_2/GX011168.MP4",
        "C0001.MP4",
        "carte/GX011169.MP4",
    ]:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    card = CardImport.objects.create(
        tournament=tournament, name="carte", folder="carte"
    )
    CardTake.objects.create(card=card, take="1169", files=["carte/GX011169.MP4"])
    baker.make("core.Game", tournament=tournament, name="3101", files=["C0001.MP4"])
    return folder


def test_the_takes_no_card_holds_are_found(api_client, tournament, rushes):
    found = api_client.get(reverse("card-disk"), {"tournament": tournament.pk}).json()

    takes = {take["take"]: take for take in found}
    assert set(takes) == {"1167", "terrain_2/1168", "C0001"}
    assert [f["name"] for f in takes["1167"]["files"]] == [
        "GX011167.MP4",
        "GX021167.MP4",
    ]
    assert takes["1167"]["duration"] == 1069.0
    # Kept, and said so: a game reads it already.
    assert takes["C0001"]["files"][0]["games"] == ["3101"]


def test_found_takes_are_imported_as_a_card_the_lane_analyses(
    api_client, tournament, rushes
):
    api_client.get(reverse("card-disk"), {"tournament": tournament.pk})

    response = api_client.post(
        reverse("card-disk-import"),
        {
            "tournament": tournament.pk,
            "field_number": 3,
            "takes": [
                {"files": ["GX011167.MP4", "GX021167.MP4"], "day_number": 1},
                {
                    "files": ["terrain_2/GX011168.MP4"],
                    "day_number": 1,
                    "field_number": 2,
                },
            ],
        },
        format="json",
    )

    assert response.status_code == 201, response.json()
    card = CardImport.objects.get(pk=response.json()["pk"])
    assert card.source == CardImport.Source.DISK
    assert card.folder == ""
    first, second = card.takes.order_by("order")
    assert first.files == ["GX011167.MP4", "GX021167.MP4"]
    assert first.file_durations == [534.5, 534.5]
    assert second.field_number == 2
    assert response.json()["progress"]["counts"]["in_place"] == 3
    assert set(enqueue_ready_takes()) == {first.pk, second.pk}


def test_a_file_of_a_card_cannot_be_imported_again(api_client, tournament, rushes):
    api_client.get(reverse("card-disk"), {"tournament": tournament.pk})

    response = api_client.post(
        reverse("card-disk-import"),
        {"tournament": tournament.pk, "takes": [{"files": ["carte/GX011169.MP4"]}]},
        format="json",
    )

    assert response.status_code == 400


def test_a_file_not_in_the_folder_is_refused(tournament, rushes):
    with pytest.raises(disk_rushes.DiskImportError):
        disk_rushes.import_takes(tournament, [{"files": ["GX099999.MP4"]}])


def test_a_take_notes_its_light_copies_and_plays_them(api_client, tournament, rushes):
    (rushes / "GL011167.LRV").write_bytes(b"x")
    api_client.get(reverse("card-disk"), {"tournament": tournament.pk})

    data = api_client.post(
        reverse("card-disk-import"),
        {
            "tournament": tournament.pk,
            "takes": [{"files": ["GX011167.MP4", "GX021167.MP4"], "day_number": 1}],
        },
        format="json",
    ).json()

    take = CardTake.objects.get(pk=data["takes"][0]["pk"])
    assert take.lrv_files == ["GL011167.LRV", ""]
    urls = data["takes"][0]["lrv_urls"]
    assert urls[0].endswith("/rushs/GL011167.LRV")
    assert urls[1] is None


def test_a_card_proxy_preset_is_its_games_proxy(api_client, tournament, rushes):
    from core.models.render_queue.ffmpeg import RenderQueueItemProxy
    from core.utils.card_games import queue_waiting_renders

    api_client.get(reverse("card-disk"), {"tournament": tournament.pk})
    data = api_client.post(
        reverse("card-disk-import"),
        {"tournament": tournament.pk, "takes": [{"files": ["GX011167.MP4"]}]},
        format="json",
    ).json()
    api_client.patch(
        reverse("card-detail", args=[data["pk"]]),
        {"proxy_preset": "medium"},
        format="json",
    )
    take = data["takes"][0]["pk"]

    api_client.post(
        reverse("card-create-games", args=[data["pk"]]),
        {"games": [{"take": take, "start": 0, "end": 300, "name": "g"}]},
        format="json",
    )

    assert RenderQueueItemProxy.objects.get().preset == "medium"
    assert queue_waiting_renders() == []
