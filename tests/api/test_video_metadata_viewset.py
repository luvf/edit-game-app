"""Tests for the VideoMetadata API: the thumbnail is taken from the render."""

from __future__ import annotations

import pytest
from django.urls import reverse
from model_bakery import baker
from PIL import Image

from core.models.media import VideoMetadata, match_title


@pytest.fixture(autouse=True)
def _no_media_io(monkeypatch):
    monkeypatch.setattr("core.models.media.get_chapters", lambda video_file: [])
    monkeypatch.setattr(
        "core.models.media.get_frame", lambda path, tc: Image.new("RGB", (20, 10))
    )
    monkeypatch.setattr(
        "core.models.media.get_frame_at",
        lambda path, seconds: Image.new("RGB", (20, 10)),
    )
    monkeypatch.setattr(
        "core.models.media.generate_miniature",
        lambda **kwargs: Image.new("RGB", (20, 10)),
    )


def _metadata(game, video=None):
    vm = VideoMetadata(
        name=game.name,
        tournament=game.tournament,
        video=video,
        team1=game.team1,
        team2=game.team2,
        time_code=0.5,
    )
    vm.save()
    return vm


class TestDetail:
    def test_names_the_game_it_publishes(self, api_client, game):
        vm = _metadata(game)
        game.video_metadata = vm
        game.save(update_fields=["video_metadata"])

        response = api_client.get(reverse("videometadata-detail", args=[vm.pk]))

        assert response.data["game_name"] == game.name

    def test_embeds_the_render_and_says_which_file_is_read(
        self, api_client, game, render_factory
    ):
        video, _ = render_factory(game, "low", "high")
        vm = _metadata(game, video)

        response = api_client.get(reverse("videometadata-detail", args=[vm.pk]))

        assert response.status_code == 200
        assert response.data["source_quality"] == "high"
        assert response.data["renders"] == {
            "low": 1,
            "medium": 0,
            "high": 1,
            "youtube": 0,
        }
        assert set(response.data["_embedded"]["video"]["files"]) == {"low", "high"}

    def test_a_metadata_without_render_has_no_source(self, api_client, game):
        vm = _metadata(game)

        response = api_client.get(reverse("videometadata-detail", args=[vm.pk]))

        assert response.data["source_quality"] is None
        assert response.data["game_name"] is None
        assert set(response.data["renders"].values()) == {0}


class TestGenerateMiniature:
    @staticmethod
    def _generate(api_client, vm, **payload):
        return api_client.post(
            reverse("videometadata-generate-miniature", args=[vm.pk]),
            payload,
            format="json",
        )

    def test_takes_the_frame_at_the_second_chosen(
        self, api_client, game, render_factory
    ):
        video, _ = render_factory(game, "youtube")
        vm = _metadata(game, video)

        response = self._generate(api_client, vm, time_seconds=754.3)

        assert response.status_code == 200
        vm.refresh_from_db()
        assert vm.time_seconds == pytest.approx(754.3)
        assert vm.miniature_image is not None

    def test_keeps_the_second_when_none_is_sent(self, api_client, game, render_factory):
        video, _ = render_factory(game, "youtube")
        vm = _metadata(game, video)
        vm.time_seconds = 12.0
        vm.save(update_fields=["time_seconds"])

        self._generate(api_client, vm, miniature_zoom=2)

        vm.refresh_from_db()
        assert vm.time_seconds == pytest.approx(12.0)

    def test_refuses_a_metadata_without_render(self, api_client, game):
        vm = _metadata(game)

        response = self._generate(api_client, vm, time_seconds=10)

        assert response.status_code == 409
        vm.refresh_from_db()
        assert vm.miniature_image is None


class TestGenerateDescription:
    """« Generate the description » writes the texts again, whatever they say."""

    def reset(self, api_client, vm):
        url = reverse("videometadata-reset-title-description", args=[vm.pk])
        return api_client.patch(url)

    def test_the_description_and_the_name_are_made_again(self, api_client, game):
        vm = _metadata(game)
        vm.description = "typed by hand"
        vm.video_name = "my own title"
        vm.save()

        response = self.reset(api_client, vm)

        assert response.status_code == 200
        vm.refresh_from_db()
        assert vm.description != "typed by hand"
        assert vm.video_name == match_title(game.team1, game.team2, game.tournament)
        assert response.data["video_name"] == vm.video_name

    def test_the_teams_chosen_are_kept(self, api_client, game):
        vm = _metadata(game)
        other = baker.make("core.Team", name="Chosen by hand")
        vm.team1 = other
        vm.save()

        self.reset(api_client, vm)

        vm.refresh_from_db()
        assert vm.team1 == other
        assert vm.video_name.startswith("Chosen by hand vs ")
