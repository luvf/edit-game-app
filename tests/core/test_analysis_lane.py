"""Tests for the analysis lane: queueing the takes, running them, the API."""

from __future__ import annotations

import numpy as np
import pytest
from django.urls import reverse
from django.utils import timezone

from core.models.card import CardImport, CardTake, GameProposal, TakeAnalysis
from core.models.disk_check import TournamentFile
from core.utils import analysis_lane
from core.utils.analysis_lane import (
    Lane,
    claim,
    enqueue_ready_takes,
    requeue,
    reset_interrupted,
)
from game_autoedit import splitter
from game_autoedit.splitter import STEP, TakeSamples


@pytest.fixture()
def card(tournament):
    card = CardImport.objects.create(
        tournament=tournament, name="Samedi", folder="samedi", field_number=3
    )
    CardTake.objects.create(
        card=card, take="1167", files=["samedi/GX011167.MP4", "samedi/GX021167.MP4"]
    )
    return card


def put_in_place(tournament, name, duration=600.0):
    path = tournament.media_path / "rushs" / name
    TournamentFile.objects.create(
        tournament=tournament,
        path=str(path),
        size=1,
        seen_at=timezone.now(),
        duration=duration,
    )


class TestQueue:
    def test_a_take_is_queued_once_all_its_files_are_in_place(self, card, tournament):
        put_in_place(tournament, "samedi/GX011167.MP4")
        assert enqueue_ready_takes() == []

        put_in_place(tournament, "samedi/GX021167.MP4")
        assert enqueue_ready_takes() == [card.takes.get().pk]
        assert enqueue_ready_takes() == []

    def test_claim_and_restart(self, card, tournament):
        for name in card.takes.get().files:
            put_in_place(tournament, name)
        enqueue_ready_takes()

        analysis = claim()

        assert analysis.status == TakeAnalysis.Status.RUNNING
        assert claim() is None
        assert reset_interrupted() == 1
        assert claim().pk == analysis.pk


class FakeSplitter:
    def probabilities(self, cls, motion):
        # Play in the middle third of the take.
        n = len(cls)
        p = np.zeros(n)
        p[n // 3 : 2 * n // 3] = 0.9
        return p


@pytest.fixture()
def ready(card, tournament, monkeypatch, tmp_path):
    for name in card.takes.get().files:
        put_in_place(tournament, name)
    enqueue_ready_takes()
    model = tmp_path / "model.joblib"
    model.write_bytes(b"x")
    monkeypatch.setattr(splitter, "model_path", lambda: model)
    monkeypatch.setattr(
        splitter.Splitter, "load", staticmethod(lambda path: FakeSplitter())
    )
    monkeypatch.setattr(
        analysis_lane, "choose_device", lambda: __import__("torch").device("cpu")
    )
    monkeypatch.setattr(Lane, "encoder", lambda self, device: object())

    def fake_read(paths, durations, encoder, progress=None):
        n = int(sum(durations) / STEP)
        if progress:
            progress(n, n)
        return TakeSamples(cls=np.zeros((n, 768)), motion=np.zeros((n, 14)), missing=2)

    monkeypatch.setattr(splitter, "read_take", fake_read)
    return card


def test_a_pass_records_the_games_it_sees(ready):
    analysis = claim()

    Lane().run(analysis)

    analysis.refresh_from_db()
    assert analysis.status == TakeAnalysis.Status.DONE
    assert analysis.done == analysis.total == 240
    assert analysis.missing == 2
    assert analysis.device == "cpu"
    proposal = GameProposal.objects.get()
    assert (proposal.start, proposal.end) == (400.0, 800.0)
    assert proposal.confidence == pytest.approx(0.9)


def test_a_pass_without_a_model_says_what_to_do(ready, monkeypatch, tmp_path):
    monkeypatch.setattr(splitter, "model_path", lambda: tmp_path / "absent.joblib")
    analysis = claim()

    Lane().run(analysis)

    analysis.refresh_from_db()
    assert analysis.status == TakeAnalysis.Status.FAILED
    assert "No splitting model" in analysis.error


def test_the_api_shows_the_pass_and_can_run_it_again(ready, api_client):
    Lane().run(claim())

    card = api_client.get(reverse("card-detail", args=[ready.pk])).json()
    take = card["takes"][0]

    assert take["analysis"]["status"] == "done"
    assert [(p["start"], p["end"]) for p in take["proposals"]] == [(400.0, 800.0)]

    response = api_client.post(reverse("card-analyse", args=[ready.pk]))

    assert response.json() == {"queued": 1, "without_files": []}
    assert TakeAnalysis.objects.get().status == "waiting"
    assert not GameProposal.objects.exists()


def test_requeue_skips_incomplete_takes_and_says_so(card):
    assert requeue(card.pk) == (0, [card.takes.get().pk])


def test_a_game_running_to_the_end_of_the_take_ends_with_it():
    from game_autoedit.splitter import propose

    # 100 samples of 5 s, but the take lasts 497 s.
    games = propose(np.full(100, 0.9), length=497.0)

    assert [(g.start, g.end) for g in games] == [(0.0, 497.0)]
