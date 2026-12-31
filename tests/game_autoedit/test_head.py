"""Tests for game_autoedit.models.head."""

from __future__ import annotations

import torch

from game_autoedit.datasets.targets import CHANNELS
from game_autoedit.models.head import EmbeddingTagger, HeadSpec

DIM = 32


class TestHeadSpec:
    def test_receptive_field_grows_with_dilations(self):
        small = HeadSpec(dilations=(1, 2, 4))
        large = HeadSpec(dilations=(1, 2, 4, 8, 16))

        assert large.receptive_field() > small.receptive_field()

    def test_receptive_field_matches_the_formula(self):
        spec = HeadSpec(dilations=(1, 2, 4))

        assert spec.receptive_field() == 1 + 4 * (1 + 2 + 4)


class TestEmbeddingTagger:
    def test_predicts_one_step_per_input_step(self):
        model = EmbeddingTagger(DIM, HeadSpec(channels=16, dilations=(1, 2)))
        out = model(torch.randn(2, 50, DIM))

        assert out.shape == (2, 50, len(CHANNELS))

    def test_same_weights_run_on_any_length(self):
        model = EmbeddingTagger(DIM, HeadSpec(channels=16, dilations=(1, 2))).eval()

        short = model(torch.randn(1, 40, DIM))
        long = model(torch.randn(1, 4000, DIM))

        assert short.shape[1] == 40
        assert long.shape[1] == 4000

    def test_a_whole_game_matches_a_slice_of_it(self):
        torch.manual_seed(0)
        model = EmbeddingTagger(DIM, HeadSpec(channels=16, dilations=(1, 2))).eval()
        game = torch.randn(1, 600, DIM)

        with torch.no_grad():
            whole = model(game)
            # Far from the edges, a slice must give the same answer as the
            # whole sequence: that is what makes single-pass inference sound.
            piece = model(game[:, 100:500])

        assert torch.allclose(whole[:, 200:400], piece[:, 100:300], atol=1e-5)

    def test_stays_small(self):
        model = EmbeddingTagger(768, HeadSpec())

        assert sum(p.numel() for p in model.parameters()) < 2_000_000


GATED = HeadSpec(
    channels=16,
    dilations=(1, 2),
    sources=((0, 8), (8, 20), (20, DIM)),
    source_channels=8,
    gate_context=3,
)


class TestSourceGate:
    def test_predicts_one_step_per_input_step(self):
        model = EmbeddingTagger(DIM, GATED)

        assert model(torch.randn(2, 50, DIM)).shape == (2, 50, len(CHANNELS))

    def test_the_weights_of_the_sources_sum_to_one(self):
        model = EmbeddingTagger(DIM, GATED).eval()

        weights = model.source_weights(torch.randn(2, 50, DIM))

        assert weights is not None
        assert weights.shape == (2, 50, 3)
        torch.testing.assert_close(weights.sum(dim=2), torch.ones(2, 50))

    def test_an_absent_source_gets_no_weight(self):
        model = EmbeddingTagger(DIM, GATED).eval()
        embeddings = torch.randn(1, 50, DIM)
        embeddings[:, 10:30, 20:] = 0

        weights = model.source_weights(embeddings)

        assert weights is not None
        assert (weights[0, 10:30, 2] == 0).all()
        assert (weights[0, :10, 2] > 0).all()

    def test_nothing_at_all_is_weighed_evenly(self):
        model = EmbeddingTagger(DIM, GATED).eval()

        weights = model.source_weights(torch.zeros(1, 5, DIM))

        assert weights is not None
        assert torch.isfinite(weights).all()
        torch.testing.assert_close(weights, torch.full((1, 5, 3), 1 / 3))

    def test_an_ungated_head_has_no_weights(self):
        model = EmbeddingTagger(DIM, HeadSpec(channels=16, dilations=(1, 2)))

        assert model.source_weights(torch.randn(1, 5, DIM)) is None

    def test_a_gated_run_reloads(self, tmp_path):
        from dataclasses import asdict

        from game_autoedit.runs import load_run

        model = EmbeddingTagger(DIM, GATED).eval()
        torch.save(
            {
                "model": model.state_dict(),
                "run": {"encoder": "a+b", "model": asdict(GATED)},
            },
            tmp_path / "best.pt",
        )

        loaded = load_run(tmp_path, torch.device("cpu"))
        embeddings = torch.randn(1, 30, DIM)

        torch.testing.assert_close(loaded.model(embeddings), model(embeddings))
