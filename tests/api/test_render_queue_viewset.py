"""Tests for the /api/render-queue/ endpoints."""

from __future__ import annotations

from unittest.mock import patch

from django.urls import reverse
from model_bakery import baker

from core.models.cut import Cut
from core.models.render_queue.base import RenderQueueItemBase

Status = RenderQueueItemBase.Status


class TestRun:
    def test_run_puts_the_job_ahead_for_the_worker(self, api_client, game):
        item = baker.make("core.RenderQueueItemProxy", game=game, status=Status.CREATED)

        response = api_client.post(reverse("renderqueue-run", args=[item.pk]))

        assert response.status_code == 200
        item.refresh_from_db()
        # The worker runs it, not the web server.
        assert item.status == Status.WAITING

    def test_run_returns_409_when_already_running(self, api_client, game):
        item = baker.make("core.RenderQueueItemProxy", game=game, status=Status.RUNNING)

        response = api_client.post(reverse("renderqueue-run", args=[item.pk]))

        assert response.status_code == 409


class TestPriority:
    def test_priority_is_changed_by_hand(self, api_client, game):
        item = baker.make("core.RenderQueueItemArchive", game=game)

        response = api_client.patch(
            reverse("renderqueue-detail", args=[item.pk]),
            {"priority": 0},
            format="json",
        )

        assert response.status_code == 200
        assert response.json()["priority"] == 0
        item.refresh_from_db()
        assert item.priority == 0

    def test_priority_above_five_is_refused(self, api_client, game):
        item = baker.make("core.RenderQueueItemProxy", game=game)

        response = api_client.patch(
            reverse("renderqueue-detail", args=[item.pk]),
            {"priority": 6},
            format="json",
        )

        assert response.status_code == 400

    def test_the_status_is_not_changed_by_a_patch(self, api_client, game):
        item = baker.make("core.RenderQueueItemProxy", game=game, status=Status.DONE)

        api_client.patch(
            reverse("renderqueue-detail", args=[item.pk]),
            {"status": Status.WAITING, "priority": 2},
            format="json",
        )

        item.refresh_from_db()
        assert item.status == Status.DONE
        assert item.priority == 2


class TestReset:
    def test_reset_returns_item_to_created(self, api_client, game):
        item = baker.make(
            "core.RenderQueueItemProxy",
            game=game,
            status=Status.FAILED,
            error="boom",
            pid=None,
        )

        response = api_client.post(reverse("renderqueue-reset", args=[item.pk]))

        assert response.status_code == 200
        item.refresh_from_db()
        assert item.status == Status.CREATED
        assert item.error == ""


class TestCounts:
    def test_counts_jobs_by_status(self, api_client, game):
        for status in (Status.DONE, Status.DONE, Status.FAILED):
            baker.make("core.RenderQueueItemProxy", game=game, status=status)

        response = api_client.get(reverse("renderqueue-counts"))

        assert response.status_code == 200
        assert response.json() == {"DONE": 2, "FAILED": 1}


class TestSerializerPolymorphicDispatch:
    def test_cut_item_exposes_cut_id_and_metadata(self, api_client, game):
        cut = Cut.objects.create(game=game, name="c1", type_cut="MAN")
        item = baker.make("core.RenderQueueItemCut", cut=cut, preset="low")

        response = api_client.get(reverse("renderqueue-detail", args=[item.pk]))

        assert response.status_code == 200
        assert response.data["cut"] == cut.pk
        # .game resolves via cut.game for cut-type items, not just proxy/archive.
        assert response.data["game"] == game.pk
        assert response.data["metadata"] == "low"

    def test_proxy_item_exposes_game_id(self, api_client, game):
        item = baker.make("core.RenderQueueItemProxy", game=game, preset="medium")

        response = api_client.get(reverse("renderqueue-detail", args=[item.pk]))

        assert response.status_code == 200
        assert response.data["game"] == game.pk
        assert response.data["cut"] is None
        assert response.data["metadata"] == "medium"


class TestListIsCheap:
    """The list reads the jobs in one query and builds no command."""

    def test_a_job_gets_its_command_when_created_not_when_listed(
        self, api_client, game
    ):
        build = "core.models.render_queue.ffmpeg.RenderQueueItemArchive.build_command"
        with patch(build, return_value=["ffmpeg", "-i", "rush.mp4", "out.mp4"]):
            item = baker.make(
                "core.RenderQueueItemArchive",
                game=game,
                status=Status.WAITING,
                preset="archive",
            )
        with patch(build) as rebuilt:
            listed = api_client.get(reverse("renderqueue-list")).json()

        rebuilt.assert_not_called()
        row = next(r for r in listed if r["pk"] == item.pk)
        assert row["command"] == "ffmpeg -i rush.mp4 out.mp4"
        assert row["metadata"] == "archive"

    def test_launching_by_hand_builds_the_command_again(self, api_client, game):
        build = "core.models.render_queue.ffmpeg.RenderQueueItemArchive.build_command"
        with patch(build, return_value=["old"]):
            item = baker.make("core.RenderQueueItemArchive", game=game)
        with patch(build, return_value=["new"]):
            api_client.post(reverse("renderqueue-run", args=[item.pk]))

        item.refresh_from_db()
        assert item.command == "new"

    def test_a_command_that_cannot_be_built_is_empty(self, game):
        build = "core.models.render_queue.ffmpeg.RenderQueueItemArchive.build_command"
        with patch(build, side_effect=FileNotFoundError("rushes gone")):
            item = baker.make("core.RenderQueueItemArchive", game=game)

        assert item.command == ""

    def test_a_finished_job_shows_the_command_it_ran(self, api_client, game):
        baker.make(
            "core.RenderQueueItemProxy",
            game=game,
            status=Status.DONE,
            command="ffmpeg ran",
        )

        listed = api_client.get(reverse("renderqueue-list")).json()

        assert listed[0]["command"] == "ffmpeg ran"
        assert listed[0]["game"] == game.pk

    def test_every_kind_of_job_comes_in_one_query(
        self, api_client, game, django_assert_max_num_queries
    ):
        cut = baker.make("core.Cut", game=game)
        baker.make("core.RenderQueueItemArchive", game=game, status=Status.DONE)
        baker.make("core.RenderQueueItemProxy", game=game, status=Status.DONE)
        baker.make("core.RenderQueueItemCut", cut=cut, status=Status.DONE)
        baker.make("core.RenderQueueItemMlCut", cut=cut, status=Status.DONE)
        baker.make(
            "core.RenderQueueItemGenCut",
            cut=cut,
            status=Status.DONE,
            rendered_path="x.mp4",
        )

        with django_assert_max_num_queries(2):
            listed = api_client.get(reverse("renderqueue-list")).json()

        assert {r["game"] for r in listed} == {game.pk}
