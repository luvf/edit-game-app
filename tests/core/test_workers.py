"""Tests for the workers: claiming jobs by kind, orphans, cancelling, lanes."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from model_bakery import baker

from core.models.card import CardImport, CardTake, SplitPreview, TakeAnalysis
from core.models.render_queue.base import RenderQueueItemBase
from core.models.render_queue.ffmpeg import RenderQueueItemProxy
from core.models.render_queue.ml_cut import RenderQueueItemMlCut
from core.models.worker import Worker
from core.tasks import claim_render_item, run_claimed_render_item
from core.utils import workers as workers_module
from core.utils.workers import (
    ANALYSIS,
    LANES,
    WorkerError,
    WorkerProcess,
    code_stamp,
    parse_kinds,
    recover_orphans,
    take_lock,
)

Status = RenderQueueItemBase.Status
PROXY = RenderQueueItemBase.JobType.GAME_PROXY


def worker(kinds="render", name="w1", **kwargs):
    return WorkerProcess(kinds=parse_kinds(kinds), name=name, **kwargs)


def alive(name, host="here"):
    return Worker.objects.create(name=name, host=host, pid=1, kinds=["game_proxy"])


class FakeLane:
    def __init__(self):
        self.ran = []

    def run(self, analysis):
        self.ran.append(("take", analysis.pk))
        TakeAnalysis.objects.filter(pk=analysis.pk).update(status="done")

    def run_preview(self, preview):
        self.ran.append(("preview", preview.pk))
        SplitPreview.objects.filter(pk=preview.pk).update(status="done")


@pytest.fixture()
def take(tournament):
    card = CardImport.objects.create(tournament=tournament, name="c", folder="c")
    return CardTake.objects.create(card=card, take="1", files=["c/GX011111.MP4"])


class TestKinds:
    def test_a_lane_stands_for_its_kinds(self):
        assert parse_kinds("gpu") == {"ml_cut", ANALYSIS}
        assert parse_kinds("encode,ml_cut") == LANES["encode"] | {"ml_cut"}

    def test_the_analysis_is_in_the_gpu_lane_not_the_encode_one(self):
        assert ANALYSIS in LANES["gpu"]
        assert ANALYSIS not in LANES["encode"]
        assert LANES["gpu"] | LANES["encode"] | LANES["upload"] == LANES["all"]

    def test_an_unknown_kind_is_refused(self):
        with pytest.raises(WorkerError):
            parse_kinds("gpu,teleport")

    def test_no_slot_is_refused(self):
        with pytest.raises(WorkerError):
            worker(slots=0)


class TestRunPending:
    def test_no_job_does_nothing(self, db):
        assert worker().run_pending() == 0

    def test_success_and_failure_are_recorded(self, game, monkeypatch):
        def execute(self):
            if self.priority == 5:
                raise RuntimeError("boom details")

        monkeypatch.setattr(RenderQueueItemProxy, "_execute", execute)
        good = baker.make("core.RenderQueueItemProxy", game=game, priority=1)
        bad = baker.make("core.RenderQueueItemProxy", game=game, priority=5)

        assert worker().run_pending() == 2

        good.refresh_from_db()
        bad.refresh_from_db()
        assert good.status == Status.DONE
        assert good.finished_at is not None
        assert bad.status == Status.FAILED
        assert "boom details" in bad.error

    def test_priority_then_age(self, game, monkeypatch):
        order = []
        monkeypatch.setattr(
            RenderQueueItemProxy, "_execute", lambda self: order.append(self.pk)
        )
        older = baker.make("core.RenderQueueItemProxy", game=game, priority=3)
        newer = baker.make("core.RenderQueueItemProxy", game=game, priority=1)
        newest = baker.make("core.RenderQueueItemProxy", game=game, priority=3)

        worker().run_pending()

        assert order == [newer.pk, older.pk, newest.pk]

    def test_a_worker_takes_only_its_kinds(self, game, monkeypatch):
        monkeypatch.setattr(RenderQueueItemProxy, "_execute", lambda self: None)
        proxy = baker.make("core.RenderQueueItemProxy", game=game)

        assert worker("gpu", name="g").run_pending() == 0
        proxy.refresh_from_db()
        assert proxy.status == Status.CREATED

        assert worker("encode", name="e").run_pending() == 1


class TestSeveralWorkers:
    def test_two_jobs_can_run_at_once(self, game):
        first = baker.make("core.RenderQueueItemProxy", game=game)
        second = baker.make("core.RenderQueueItemProxy", game=game)

        a = claim_render_item([PROXY], "a")
        b = claim_render_item([PROXY], "b")

        assert {a.pk, b.pk} == {first.pk, second.pk}
        assert RenderQueueItemBase.objects.filter(status=Status.RUNNING).count() == 2
        assert claim_render_item([PROXY], "c") is None

    def test_a_job_another_worker_took_back_is_left_alone(self, game, monkeypatch):
        monkeypatch.setattr(RenderQueueItemProxy, "_execute", lambda self: None)
        baker.make("core.RenderQueueItemProxy", game=game)
        item = claim_render_item([PROXY], "a")
        RenderQueueItemBase.objects.filter(pk=item.pk).update(worker="b")

        run_claimed_render_item(item)

        item.refresh_from_db()
        assert item.status == Status.RUNNING
        assert item.worker == "b"


class TestOrphans:
    def test_the_job_of_a_silent_worker_is_queued_again(self, game):
        gone = alive("gone")
        Worker.objects.filter(pk=gone.pk).update(
            seen_at=timezone.now() - timedelta(minutes=5)
        )
        item = baker.make(
            "core.RenderQueueItemProxy", game=game, status=Status.RUNNING, worker="gone"
        )

        assert recover_orphans(alive=Worker.alive_names(), host="here") == [item.pk]
        item.refresh_from_db()
        assert item.status == Status.CREATED
        assert item.worker == ""

    def test_the_job_of_a_living_worker_is_kept(self, game):
        alive("busy")
        item = baker.make(
            "core.RenderQueueItemProxy", game=game, status=Status.RUNNING, worker="busy"
        )

        assert recover_orphans(alive=Worker.alive_names(), host="here") == []
        item.refresh_from_db()
        assert item.status == Status.RUNNING

    def test_a_process_is_killed_only_on_its_own_machine(self, game, monkeypatch):
        killed = []
        monkeypatch.setattr(
            RenderQueueItemBase, "terminate_pid", staticmethod(killed.append)
        )
        monkeypatch.setattr(workers_module, "is_job_process", lambda pid: True)
        Worker.objects.create(
            name="far",
            host="elsewhere",
            pid=1,
            seen_at=timezone.now() - timedelta(hours=1),
        )
        Worker.objects.create(
            name="near", host="here", pid=1, seen_at=timezone.now() - timedelta(hours=1)
        )
        baker.make("core.RenderQueueItemProxy", game=game, status=Status.RUNNING,
                   worker="far", pid=111)  # fmt: skip
        baker.make("core.RenderQueueItemProxy", game=game, status=Status.RUNNING,
                   worker="near", pid=222)  # fmt: skip

        recover_orphans(alive=set(), host="here")

        assert killed == [222]

    def test_a_pid_now_of_another_program_is_not_killed(self, game, monkeypatch):
        killed = []
        monkeypatch.setattr(
            RenderQueueItemBase, "terminate_pid", staticmethod(killed.append)
        )
        monkeypatch.setattr(workers_module, "is_job_process", lambda pid: False)
        Worker.objects.create(name="near", host="here", pid=1)
        baker.make("core.RenderQueueItemProxy", game=game, status=Status.RUNNING,
                   worker="near", pid=222)  # fmt: skip

        assert len(recover_orphans(alive=set(), host="here")) == 1
        assert killed == []

    def test_a_restarted_worker_takes_back_its_own_leftovers(self, game, monkeypatch):
        monkeypatch.setattr(RenderQueueItemProxy, "_execute", lambda self: None)
        alive("w1")
        item = baker.make(
            "core.RenderQueueItemProxy", game=game, status=Status.RUNNING, worker="w1"
        )

        assert worker().run_pending() == 1
        item.refresh_from_db()
        assert item.status == Status.DONE

    def test_the_analysis_of_a_silent_worker_is_queued_again(self, take):
        analysis = TakeAnalysis.objects.create(
            take=take, status=TakeAnalysis.Status.RUNNING, worker="gone"
        )

        recover_orphans(alive=set(), host="here")

        analysis.refresh_from_db()
        assert analysis.status == TakeAnalysis.Status.WAITING
        assert analysis.worker == ""

    def test_a_stopping_worker_puts_its_jobs_back(self, game, take):
        w = worker()
        w.register()
        item = baker.make(
            "core.RenderQueueItemProxy", game=game, status=Status.RUNNING, worker="w1"
        )
        analysis = TakeAnalysis.objects.create(
            take=take, status=TakeAnalysis.Status.RUNNING, worker="w1"
        )

        w.unregister()

        item.refresh_from_db()
        analysis.refresh_from_db()
        assert item.status == Status.CREATED
        assert analysis.status == TakeAnalysis.Status.WAITING
        assert not Worker.objects.filter(name="w1").exists()


class TestCancel:
    def test_reset_of_a_running_job_asks_its_worker(self, game, monkeypatch):
        monkeypatch.setattr(
            "os.kill", lambda *_a: pytest.fail("the web server must not kill")
        )
        item = baker.make("core.RenderQueueItemProxy", game=game, status=Status.RUNNING,
                          worker="far", pid=1234)  # fmt: skip

        item.reset()

        item.refresh_from_db()
        assert item.status == Status.RUNNING
        assert item.cancel_requested

    def test_the_worker_stops_the_process_then_queues_it_again(self, game, monkeypatch):
        killed = []
        monkeypatch.setattr(
            RenderQueueItemBase, "terminate_pid", staticmethod(killed.append)
        )
        monkeypatch.setattr(workers_module, "is_job_process", lambda pid: True)

        states = []

        def execute(self):
            if states:  # Its second run, once back in the queue.
                return
            RenderQueueItemBase.objects.filter(pk=self.pk).update(pid=4321)
            RenderQueueItemBase.objects.get(pk=self.pk).reset()
            w.stop_cancelled()
            raise RuntimeError("killed")

        def run_claimed(item):
            run_claimed_render_item(item)
            states.append(RenderQueueItemBase.objects.get(pk=item.pk))

        monkeypatch.setattr(RenderQueueItemProxy, "_execute", execute)
        monkeypatch.setattr(workers_module, "run_claimed_render_item", run_claimed)
        w = worker()
        baker.make("core.RenderQueueItemProxy", game=game)

        assert w.run_pending() == 2

        assert killed == [4321]
        back, done = states
        assert back.status == Status.CREATED
        assert not back.cancel_requested
        assert back.error == ""
        assert done.status == Status.DONE


class TestGpuLane:
    def test_previews_first_then_priority_with_the_analysis_as_an_ml_cut(
        self, game, take, monkeypatch
    ):
        order = []
        monkeypatch.setattr(
            RenderQueueItemMlCut, "_execute", lambda self: order.append(("ml", self.pk))
        )
        cut = baker.make("core.Cut", game=game)
        old_ml = baker.make("core.RenderQueueItemMlCut", cut=cut, priority=2)
        analysis = TakeAnalysis.objects.create(take=take)
        by_hand = baker.make("core.RenderQueueItemMlCut", cut=cut, priority=1)
        preview = SplitPreview.objects.create(samples=3, status="waiting")
        lane = FakeLane()
        w = worker("gpu")
        w._lane = lane
        lane.ran = order

        assert w.run_pending() == 4

        assert order == [
            ("preview", preview.pk),
            ("ml", by_hand.pk),
            ("ml", old_ml.pk),
            ("take", analysis.pk),
        ]

    def test_only_one_analysis_worker_does_the_upkeep(self, db, monkeypatch):
        ran = []
        monkeypatch.setattr(
            "core.utils.card_games.queue_waiting_renders", lambda: ran.append(1)
        )
        Worker.objects.create(name="a-first", host="h", pid=1, kinds=[ANALYSIS])
        Worker.objects.create(name="b-second", host="h", pid=1, kinds=[ANALYSIS])

        worker("gpu", name="b-second").upkeep()
        assert ran == []
        worker("gpu", name="a-first").upkeep()
        assert ran == [1]


class TestLocks:
    def test_one_worker_per_name_on_a_machine(self, monkeypatch, tmp_path):
        monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
        first = take_lock("render")
        try:
            assert first is not None
            assert take_lock("render") is None
            other = take_lock("analysis")
            assert other is not None
            other.close()
        finally:
            first.close()

    def test_the_code_stamp_follows_a_change(self, tmp_path):
        import os

        code = tmp_path / "core" / "x.py"
        code.parent.mkdir()
        code.write_text("")
        os.utime(code, (1000, 1000))
        before = code_stamp(tmp_path)
        os.utime(code, (2000, 2000))

        assert code_stamp(tmp_path) != before


class TestJobMemoryLimit:
    def test_the_command_is_left_alone_without_a_limit(self, settings):
        from core.models.render_queue import base

        settings.JOB_MEMORY_MAX = ""

        assert base.with_memory_limit(["ffmpeg", "-i", "a"]) == ["ffmpeg", "-i", "a"]

    def test_the_command_runs_in_a_capped_scope(self, settings, monkeypatch):
        from core.models.render_queue import base

        settings.JOB_MEMORY_MAX = "16G"
        monkeypatch.setattr(base, "_can_limit_memory", lambda: True)

        command = base.with_memory_limit(["ffmpeg", "-i", "a"])

        assert command[:3] == ["systemd-run", "--user", "--scope"]
        assert "MemoryMax=16G" in command
        assert command[-3:] == ["ffmpeg", "-i", "a"]

    def test_without_systemd_the_limit_is_skipped(self, settings, monkeypatch):
        from core.models.render_queue import base

        settings.JOB_MEMORY_MAX = "16G"
        monkeypatch.setattr(base, "_can_limit_memory", lambda: False)

        assert base.with_memory_limit(["ffmpeg"]) == ["ffmpeg"]
