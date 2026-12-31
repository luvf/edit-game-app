"""Tests for making games from the takes of a card."""

from __future__ import annotations

import pytest
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from core.models.card import CardImport, CardTake, GameProposal
from core.models.disk_check import TournamentFile
from core.models.game import Game
from core.models.render_queue.ffmpeg import RenderQueueItemArchive, RenderQueueItemProxy
from core.utils.card_games import CardGameError, span_of


class TestSpan:
    def test_inside_one_chapter(self):
        span = span_of([534.5, 534.5, 300.0], 100.0, 400.0)

        assert (span.first, span.last, span.start, span.end) == (0, 0, 100.0, 400.0)

    def test_across_chapters(self):
        span = span_of([534.5, 534.5, 300.0], 500.0, 1200.0)

        assert (span.first, span.last, span.start) == (0, 2, 500.0)
        assert span.end == pytest.approx(131.0)

    def test_to_the_end_of_the_take(self):
        span = span_of([534.5, 534.5], 600.0, 1069.0)

        assert (span.first, span.last, span.end) == (1, 1, None)
        assert span.start == pytest.approx(65.5)

    @pytest.mark.parametrize(("start", "end"), [(-1, 10), (10, 10), (0, 2000)])
    def test_out_of_the_take(self, start, end):
        with pytest.raises(CardGameError):
            span_of([534.5, 534.5], start, end)


@pytest.fixture()
def card(tournament):
    card = CardImport.objects.create(
        tournament=tournament, name="Samedi", folder="samedi", field_number=3
    )
    take = CardTake.objects.create(
        card=card,
        take="1167",
        files=["samedi/GX011167.MP4", "samedi/GX021167.MP4"],
        day_number=1,
    )
    for name in take.files:
        TournamentFile.objects.create(
            tournament=tournament,
            path=str(tournament.media_path / "rushs" / name),
            size=1,
            seen_at=timezone.now(),
            duration=534.5,
        )
    GameProposal.objects.create(take=take, start=110, end=900, confidence=0.9)
    return card


def post(api_client, card, games):
    return api_client.post(
        reverse("card-create-games", args=[card.pk]), {"games": games}, format="json"
    )


def test_games_are_made_cut_to_their_span_and_queued(api_client, card):
    take = card.takes.get()
    team1, team2 = baker.make("core.Team", _quantity=2)
    proposal = take.proposals.get()

    response = post(
        api_client,
        card,
        [
            {
                "take": take.pk,
                "start": 110,
                "end": 900,
                "name": "3101 A vs B 1a10",
                "field_number": 3,
                "day_number": 1,
                "game_number": 1,
                "team1": reverse("team-detail", args=[team1.pk]),
                "team2": team2.pk,
                "win_condition": "1a10",
                "proposal": proposal.pk,
            },
            {"take": take.pk, "start": 950, "end": 1069, "name": "3102"},
        ],
    )

    assert response.status_code == 201, response.json()
    first, second = Game.objects.order_by("pk")
    assert first.files == ["samedi/GX011167.MP4", "samedi/GX021167.MP4"]
    assert first.source_start == 110.0
    assert first.source_end == pytest.approx(365.5)
    assert (first.field_number, first.day_number, first.game_number) == (3, 1, 1)
    assert (first.team1, first.team2) == (team1, team2)
    assert second.files == ["samedi/GX021167.MP4"]
    assert second.source_end is None
    proposal.refresh_from_db()
    assert proposal.game == first
    assert RenderQueueItemProxy.objects.count() == 2
    # No archive: it is asked for on the game's page.
    assert not RenderQueueItemArchive.objects.exists()


def test_nothing_is_made_when_one_game_is_wrong(api_client, card):
    take = card.takes.get()

    response = post(
        api_client,
        card,
        [
            {"take": take.pk, "start": 0, "end": 500, "name": "ok"},
            {"take": take.pk, "start": 0, "end": 5000, "name": "trop long"},
        ],
    )

    assert response.status_code == 400
    assert not Game.objects.exists()


def test_a_take_of_another_card_is_refused(api_client, card, tournament):
    other = CardImport.objects.create(tournament=tournament, name="x", folder="x")
    take = CardTake.objects.create(card=other, take="1", files=["x/a.MP4"])

    response = post(api_client, card, [{"take": take.pk, "start": 0, "end": 10}])

    assert response.status_code == 400


def test_the_take_brings_its_urls_durations_and_curve(api_client, card):
    data = api_client.get(reverse("card-detail", args=[card.pk])).json()
    take = data["takes"][0]

    assert take["urls"][0].endswith("/rushs/samedi/GX011167.MP4")
    assert take["durations"] == [534.5, 534.5]
    assert take["curve"] == []
    assert take["proposals"][0]["game"] is None


def test_a_take_still_on_its_way_is_placed_by_its_sent_durations(
    api_client, card, tournament
):
    from core.models.disk_check import TournamentFile

    TournamentFile.objects.all().delete()
    take = card.takes.get()
    take.file_durations = [534.5, 534.5]
    take.save()

    data = api_client.get(reverse("card-detail", args=[card.pk])).json()
    assert data["takes"][0]["durations"] == [534.5, 534.5]

    response = post(api_client, card, [{"take": take.pk, "start": 600, "end": 900}])

    assert response.status_code == 201, response.json()
    game = Game.objects.get()
    assert game.files == ["samedi/GX021167.MP4"]
    # Its rushes are not there yet: its renders wait for them.
    assert not RenderQueueItemProxy.objects.exists()

    for name in take.files:
        TournamentFile.objects.create(
            tournament=tournament,
            path=str(tournament.media_path / "rushs" / name),
            size=1,
            seen_at=timezone.now(),
            duration=534.5,
        )
    from core.utils.card_games import queue_waiting_renders

    assert queue_waiting_renders() == [game.pk]
    assert RenderQueueItemProxy.objects.count() == 1
    assert not RenderQueueItemArchive.objects.exists()
    assert queue_waiting_renders() == []


def test_a_game_can_run_on_in_the_next_take(api_client, card, tournament):
    """The camera stopped and started again during the game."""
    first = card.takes.get()
    second = CardTake.objects.create(
        card=card,
        take="1168",
        files=["samedi/GX011168.MP4"],
        day_number=1,
        order=1,
        file_durations=[300.0],
    )

    response = post(
        api_client,
        card,
        [{"take": first.pk, "start": 900, "end": 120, "end_take": second.pk}],
    )

    assert response.status_code == 201, response.json()
    game = Game.objects.get()
    assert game.files == [
        "samedi/GX021167.MP4",
        "samedi/GX011168.MP4",
    ]
    assert game.source_start == pytest.approx(365.5)
    assert game.source_end == pytest.approx(120.0)


@pytest.mark.parametrize(("order", "day"), [(0, 1), (2, 2)])
def test_a_game_never_runs_back_nor_over_a_day(api_client, card, order, day):
    first = card.takes.get()
    first.order = 1
    first.save()
    other = CardTake.objects.create(
        card=card,
        take="9",
        files=["samedi/GX019999.MP4"],
        day_number=day,
        order=order,
        file_durations=[300.0],
    )

    response = post(
        api_client,
        card,
        [{"take": first.pk, "start": 900, "end": 120, "end_take": other.pk}],
    )

    assert response.status_code == 400
    assert not Game.objects.exists()


def test_cards_are_in_the_admin(admin_client, card):
    for name in (
        "cardimport",
        "cardtake",
        "takeanalysis",
        "gameproposal",
        "splitpreview",
    ):
        assert (
            admin_client.get(reverse(f"admin:core_{name}_changelist")).status_code
            == 200
        )
    assert (
        admin_client.get(
            reverse("admin:core_cardimport_change", args=[card.pk])
        ).status_code
        == 200
    )


def _light_copies(card, *, recorded):
    """Note the take's light copies; record the first `recorded` of them."""
    take = card.takes.get()
    take.lrv_files = ["samedi/GL011167.LRV", "samedi/GL021167.LRV"]
    take.save()
    for name in take.lrv_files[:recorded]:
        TournamentFile.objects.create(
            tournament=card.tournament,
            path=str(card.tournament.media_path / "rushs" / name),
            size=1,
            seen_at=timezone.now(),
        )
    return take


def test_a_proxy_is_made_from_the_light_copies_when_all_are_there(api_client, card):
    take = _light_copies(card, recorded=2)
    # Its videos are not there yet (their lengths were sent): the light
    # copies are enough.
    take.file_durations = [534.5, 534.5]
    take.save()
    TournamentFile.objects.filter(path__endswith=".MP4").delete()

    response = post(api_client, card, [{"take": take.pk, "start": 110, "end": 900}])

    assert response.status_code == 201, response.json()
    item = RenderQueueItemProxy.objects.get()
    assert item.preset == "low_lrv"
    rushs = card.tournament.media_path / "rushs"
    assert item.get_source_files() == [
        rushs / "samedi/GL011167.LRV",
        rushs / "samedi/GL021167.LRV",
    ]
    # Cut as its rushes are: the same frames.
    assert item.game.trim_for(item.get_source_files()) == item.game.rush_trim


def test_a_game_missing_a_light_copy_gets_a_low_proxy(api_client, card):
    take = _light_copies(card, recorded=1)

    post(api_client, card, [{"take": take.pk, "start": 110, "end": 900}])

    assert RenderQueueItemProxy.objects.get().preset == "low"


def test_a_light_copy_on_its_way_is_waited_for(api_client, card):
    from core.models.disk_check import RushUpload

    take = _light_copies(card, recorded=1)
    baker.make(
        RushUpload,
        tournament=card.tournament,
        name="samedi/GL021167.LRV",
        status=RushUpload.Status.RECEIVING,
    )

    post(api_client, card, [{"take": take.pk, "start": 110, "end": 900}])

    assert not RenderQueueItemProxy.objects.exists()


def test_a_card_sent_notes_its_light_copies_and_their_state(api_client, tournament):
    response = api_client.post(
        reverse("card-list"),
        {
            "tournament": tournament.pk,
            "name": "Samedi",
            "takes": [{"take": "1167", "files": ["GX011167.MP4"]}],
        },
        format="json",
    )

    assert response.status_code == 201, response.json()
    data = response.json()
    assert data["proxy_preset"] == "low_lrv"
    assert data["takes"][0]["lrv_files"] == ["samedi/GL011167.LRV"]
    assert data["progress"]["files"]["samedi/GL011167.LRV"] == "to_send"
    assert data["progress"]["total"] == 1
