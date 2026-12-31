"""The presets that may be asked for; the others stay known, not offered."""

import pytest
from model_bakery import baker

from core.models.render_presets import CUT_PRESETS, PROXY_PRESETS
from core.models.render_queue.ffmpeg import RenderQueueItemCut

pytestmark = pytest.mark.django_db


class TestOffered:
    def test_a_cut_is_rendered_in_low_medium_high_or_for_youtube(self):
        assert CUT_PRESETS == ("low", "medium", "high_av1", "youtube")

    @pytest.mark.parametrize("preset", ["high", "low_av1", "medium_av1", "nope"])
    def test_an_old_preset_is_not_queued_for_a_cut(self, preset):
        cut = baker.make("core.Cut")
        with pytest.raises(ValueError, match="Preset must be one of"):
            cut.enqueue_cut_render(preset=preset)

    @pytest.mark.parametrize("preset", ["high", "low_av1", "medium_av1"])
    def test_an_old_preset_is_not_queued_for_a_proxy(self, preset):
        game = baker.make("core.Game")
        with pytest.raises(ValueError, match="Preset must be one of"):
            game.enqueue_proxy_render(preset=preset)

    def test_the_light_copies_proxy_stays(self):
        assert "low_lrv" in PROXY_PRESETS


class TestStillKnown:
    @pytest.mark.parametrize(
        "preset", ["high", "low_av1", "medium_av1", "high_av1", "youtube"]
    )
    def test_the_render_jobs_keep_the_arguments_of_every_preset(self, preset):
        assert preset in RenderQueueItemCut.PRESET_ARGS_CPU
