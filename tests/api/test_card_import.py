"""Tests for the SD cards unloaded whole into a tournament."""

from __future__ import annotations

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models.card import CardImport, CardTake
from core.models.disk_check import RushUpload, TournamentFile
from core.utils import rush_upload


@pytest.fixture(autouse=True)
def _readable(monkeypatch):
    """Let ffprobe read every upload."""
    monkeypatch.setattr(
        rush_upload,
        "probe",
        lambda path: {
            "duration": 12.5,
            "frames": None,
            "video_codec": "",
            "width": None,
            "height": None,
            "frame_rate": "",
            "video_bitrate": None,
            "audio_codec": "",
            "audio_rate": None,
            "audio_channels": None,
            "recorded_at": None,
            "timecode": "",
            "firmware": "",
            "latitude": None,
            "longitude": None,
            "media_summary": "",
        },
    )


def card_body(tournament, **fields):
    return {
        "tournament": tournament.pk,
        "name": "Samedi terrain 3",
        "field_number": 3,
        "clock_offset": 0,
        "takes": [
            {
                "take": "1167",
                "files": ["GX011167.MP4", "GX021167.MP4"],
                "recorded_at": "2026-09-04T19:38:06Z",
                "duration": 1069.0,
                "size": 8_000_000_000,
                "day_number": 1,
            },
            {"take": "C0383", "files": ["C0383.MP4"], "duration": 60, "day_number": 2},
        ],
        **fields,
    }


class TestCreate:
    def test_a_card_puts_its_files_in_a_folder_of_its_own(self, api_client, tournament):
        response = api_client.post(
            reverse("card-list"), card_body(tournament, renamed=True), format="json"
        )

        assert response.status_code == 201
        data = response.json()
        assert data["folder"] == "samedi_terrain_3"
        # Always a sub-folder, whatever the page asks.
        assert data["renamed"] is False
        assert data["takes"][0]["files"] == [
            "samedi_terrain_3/GX011167.MP4",
            "samedi_terrain_3/GX021167.MP4",
        ]
        assert data["takes"][1]["order"] == 1
        assert data["progress"]["counts"]["to_send"] == 3

    def test_a_card_of_a_name_taken_gets_its_own_folder(self, api_client, tournament):
        api_client.post(reverse("card-list"), card_body(tournament), format="json")
        response = api_client.post(
            reverse("card-list"), card_body(tournament, renamed=True), format="json"
        )

        assert response.status_code == 201, response.json()
        data = response.json()
        # The name is taken: the prefix is the card's own, with its suffix.
        assert data["folder"] == "samedi_terrain_3_2"
        assert data["takes"][0]["files"] == [
            "samedi_terrain_3_2/GX011167.MP4",
            "samedi_terrain_3_2/GX021167.MP4",
        ]

    def test_a_card_without_a_name_puts_its_files_in_the_rushes(
        self, api_client, tournament
    ):
        for _ in range(2):
            response = api_client.post(
                reverse("card-list"), card_body(tournament, name=""), format="json"
            )
            assert response.status_code == 201, response.json()

        data = response.json()
        assert data["folder"] == ""
        assert data["takes"][0]["files"] == ["GX011167.MP4", "GX021167.MP4"]
        assert CardImport.objects.count() == 2

    def test_a_folder_is_the_name_with_underscores(self, api_client, tournament):
        response = api_client.post(
            reverse("card-list"),
            card_body(tournament, name="  Terrain 3   Été "),
            format="json",
        )

        assert response.json()["folder"] == "terrain_3_ete"

    def test_two_cards_of_one_name_get_two_folders(self, api_client, tournament):
        for _ in range(2):
            api_client.post(reverse("card-list"), card_body(tournament), format="json")

        assert sorted(CardImport.objects.values_list("folder", flat=True)) == [
            "samedi_terrain_3",
            "samedi_terrain_3_2",
        ]

    @pytest.mark.parametrize(
        "takes",
        [
            [],
            [{"take": "1", "files": []}],
            [{"take": "1", "files": ["../x.MP4"]}],
            [{"take": "1", "files": ["a/x.MP4"]}],
            [{"take": "1", "files": ["x.MP4"]}, {"take": "2", "files": ["x.MP4"]}],
        ],
    )
    def test_bad_takes_are_refused(self, api_client, tournament, takes):
        response = api_client.post(
            reverse("card-list"), card_body(tournament, takes=takes), format="json"
        )

        assert response.status_code == 400
        assert not CardImport.objects.exists()


class TestProgress:
    def test_each_file_says_where_it_stands(self, api_client, tournament):
        card = api_client.post(
            reverse("card-list"), card_body(tournament), format="json"
        ).json()
        rushs = tournament.media_path / "rushs"
        TournamentFile.objects.create(
            tournament=tournament,
            path=str(rushs / card["folder"] / "GX011167.MP4"),
            size=1,
            seen_at=timezone.now(),
        )
        RushUpload.objects.create(
            tournament=tournament,
            name=f"{card['folder']}/GX021167.MP4",
            size=1,
            staging_path="/x",
            status=RushUpload.Status.TRANSFERRING,
        )

        progress = api_client.get(reverse("card-detail", args=[card["pk"]])).json()[
            "progress"
        ]

        # The light copies are given too, out of the counts.
        assert progress["files"] == {
            f"{card['folder']}/GL011167.LRV": "to_send",
            f"{card['folder']}/GL021167.LRV": "to_send",
            f"{card['folder']}/C0383.LRV": "to_send",
            f"{card['folder']}/GX011167.MP4": "in_place",
            f"{card['folder']}/GX021167.MP4": "copying",
            f"{card['folder']}/C0383.MP4": "to_send",
        }
        assert progress["counts"] == {
            "to_send": 1,
            "partial": 0,
            "copying": 1,
            "failed": 0,
            "in_place": 1,
        }

    def test_an_upload_left_half_way_can_be_taken_up(self, api_client, tournament):
        card = api_client.post(
            reverse("card-list"), card_body(tournament), format="json"
        ).json()
        RushUpload.objects.create(
            tournament=tournament,
            name=f"{card['folder']}/C0383.MP4",
            size=10,
            staging_path="/x",
            status=RushUpload.Status.RECEIVING,
        )

        progress = api_client.get(reverse("card-detail", args=[card["pk"]])).json()[
            "progress"
        ]

        assert progress["files"][f"{card['folder']}/C0383.MP4"] == "partial"

    def test_a_file_sent_under_its_card_name_counts(self, api_client, tournament):
        card = api_client.post(
            reverse("card-list"), card_body(tournament), format="json"
        ).json()
        name = f"{card['folder']}/C0383.MP4"
        url = reverse("tournament-upload-rush", args=[tournament.pk])
        api_client.generic(
            "POST",
            f"{url}?name={name}&offset=0&total=3",
            b"abc",
            content_type="application/octet-stream",
        )
        rush_upload.transfer_upload(RushUpload.objects.get().pk)

        progress = api_client.get(reverse("card-detail", args=[card["pk"]])).json()[
            "progress"
        ]

        assert progress["files"][name] == "in_place"


class TestListAndChange:
    def test_cards_of_one_tournament(self, api_client, tournament):
        api_client.post(reverse("card-list"), card_body(tournament), format="json")

        listed = api_client.get(reverse("card-list"), {"tournament": tournament.pk})
        other = api_client.get(reverse("card-list"), {"tournament": tournament.pk + 1})

        assert len(listed.json()) == 1
        assert other.json() == []

    def test_settings_change_takes_stay(self, api_client, tournament):
        card = api_client.post(
            reverse("card-list"), card_body(tournament), format="json"
        ).json()

        response = api_client.patch(
            reverse("card-detail", args=[card["pk"]]),
            {"field_number": 5, "fields_per_take": True, "takes": []},
            format="json",
        )

        assert response.status_code == 200
        assert response.json()["field_number"] == 5
        assert CardTake.objects.count() == 2

    def test_deleting_a_card_keeps_its_files(self, api_client, tournament):
        card = api_client.post(
            reverse("card-list"), card_body(tournament), format="json"
        ).json()
        rush = tournament.media_path / "rushs" / card["folder"] / "C0383.MP4"
        rush.parent.mkdir(parents=True, exist_ok=True)
        rush.write_bytes(b"x")

        api_client.delete(reverse("card-detail", args=[card["pk"]]))

        assert rush.exists()
        assert not CardTake.objects.exists()

    def test_a_take_field_follows_the_card_unless_set_per_take(self, tournament):
        card = CardImport.objects.create(
            tournament=tournament, name="c", folder="c", field_number=3
        )
        take = CardTake.objects.create(card=card, take="1", files=[], field_number=7)

        assert take.field == 3
        card.fields_per_take = True
        assert take.field == 7
