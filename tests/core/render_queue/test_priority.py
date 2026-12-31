"""Priorities of render queue jobs: defaults by type, and launching by hand."""

from __future__ import annotations

import pytest
from model_bakery import baker

from core.models.render_queue.base import LAUNCHED_PRIORITY


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("core.RenderQueueItemMlCut", 2),
        ("core.RenderQueueItemGenCut", 2),
        ("core.RenderQueueItemCut", 3),
        ("core.RenderQueueItemProxy", 3),
        ("core.RenderQueueItemArchive", 4),
    ],
)
def test_a_new_job_takes_its_type_default(db, model, expected):
    assert baker.make(model).priority == expected


def test_a_bare_test_render_is_a_normal_render(db):
    assert baker.make("core.RenderQueueItemCut", bare=True).priority == 3


def test_a_priority_given_at_creation_is_kept(db):
    assert baker.make("core.RenderQueueItemArchive", priority=0).priority == 0


def test_launching_a_job_raises_it_to_the_launched_priority(db):
    item = baker.make("core.RenderQueueItemArchive")

    item.run_now()
    item.refresh_from_db()

    assert item.priority == LAUNCHED_PRIORITY


def test_launching_keeps_a_priority_of_zero(db):
    item = baker.make("core.RenderQueueItemProxy", priority=0)

    item.run_now()
    item.refresh_from_db()

    assert item.priority == 0
