"""A small linear classifier, for the questions too rare to train a head on.

The side of a point taught the lesson (see `models.side`): a question with a
few hundred examples, asked as one more channel of the tagger, learns a
constant; asked apart, of a pooled window, it learns in seconds and leaves the
boundaries alone. False starts and side switches are rarer still, so they get
the same treatment: standardised features, one linear layer, strong decay.

A fitted probe is a handful of numbers (`Scorer`): a cut's comment carries
it, and a re-decode in the web process scores with numpy alone.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import torch
from torch import nn

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class ProbeFit:
    """How a probe is fitted.

    `positive_weight` scales the loss of the positives: a false start is one
    start in a hundred, and without it the probe answers "no" everywhere.
    None weighs them by their rarity.
    """

    epochs: int = 400
    learning_rate: float = 0.05
    weight_decay: float = 0.1
    positive_weight: float | None = None


class LinearProbe(nn.Module):
    """Standardise, then one linear layer to a logit."""

    def __init__(self, dim: int, fit: ProbeFit | None = None) -> None:
        """Build the probe for `dim`-wide features."""
        super().__init__()
        self.fit_spec = fit or ProbeFit()
        self.register_buffer("mean", torch.zeros(dim))
        self.register_buffer("scale", torch.ones(dim))
        self.linear = nn.Linear(dim, 1)

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        """Return one logit per row of `features`."""
        logits: torch.Tensor = self.linear((features - self.mean) / self.scale).squeeze(
            -1
        )
        return logits

    @torch.no_grad()
    def probabilities(self, features: np.ndarray) -> np.ndarray:
        """Return the probability of the positive class for every row."""
        self.eval()
        tensor = torch.from_numpy(np.asarray(features, dtype=np.float32))
        tensor = tensor.to(self.mean.device)
        values: np.ndarray = torch.sigmoid(self(tensor)).cpu().numpy()
        return values

    def fit(self, features: np.ndarray, targets: np.ndarray) -> float:
        """Fit on `features` and 0/1 `targets`; return the final loss."""
        device = self.mean.device
        tensor = torch.from_numpy(np.asarray(features, dtype=np.float32)).to(device)
        labels = torch.from_numpy(np.asarray(targets, dtype=np.float32)).to(device)
        self.mean.copy_(tensor.mean(0))
        self.scale.copy_(tensor.std(0).clamp_min(1e-6))

        positives = float(labels.sum())
        weight = self.fit_spec.positive_weight
        if weight is None:
            weight = (len(labels) - positives) / max(positives, 1.0)
        pos_weight = torch.tensor(max(weight, 1.0), device=device)

        self.train()
        optimiser = torch.optim.Adam(
            self.linear.parameters(),
            lr=self.fit_spec.learning_rate,
            weight_decay=self.fit_spec.weight_decay,
        )
        loss = torch.zeros(())
        for _ in range(self.fit_spec.epochs):
            optimiser.zero_grad()
            loss = nn.functional.binary_cross_entropy_with_logits(
                self(tensor), labels, pos_weight=pos_weight
            )
            loss.backward()  # type: ignore[no-untyped-call]
            optimiser.step()
        self.eval()
        return float(loss)

    def save(self, path: Path, extra: dict[str, Any] | None = None) -> None:
        """Write the probe, how it was fitted, and what it was fitted on."""
        torch.save(
            {
                "state": self.state_dict(),
                "dim": int(self.mean.shape[0]),
                "fit": asdict(self.fit_spec),
                "extra": extra or {},
            },
            path,
        )

    @classmethod
    def load(
        cls, path: Path, device: torch.device | None = None
    ) -> tuple[LinearProbe, dict[str, Any]]:
        """Return the probe stored at `path`, and what was saved with it."""
        payload: dict[str, Any] = torch.load(
            path, map_location=device or "cpu", weights_only=False
        )
        probe = cls(int(payload["dim"]), ProbeFit(**payload["fit"]))
        probe.load_state_dict(payload["state"])
        probe.eval()
        return probe.to(device or "cpu"), dict(payload.get("extra", {}))


@dataclass(frozen=True)
class Scorer:
    """A fitted probe as plain numbers: what a cut's comment carries.

    Scored with numpy alone, so a re-decode in the web process needs neither
    torch nor the weights file.
    """

    mean: np.ndarray
    scale: np.ndarray
    weight: np.ndarray
    bias: float

    @classmethod
    def of(cls, probe: LinearProbe) -> Scorer:
        """Return the numbers of a fitted probe."""
        return cls(
            mean=probe.mean.cpu().numpy().astype(np.float64),
            scale=probe.scale.cpu().numpy().astype(np.float64),
            weight=probe.linear.weight.detach().cpu().numpy()[0].astype(np.float64),
            bias=float(probe.linear.bias.detach().cpu().numpy()[0]),
        )

    def probability(self, readings: np.ndarray) -> float:
        """Return the probability of the positive class for one row of readings."""
        logit = float(((readings - self.mean) / self.scale) @ self.weight) + self.bias
        return float(1.0 / (1.0 + np.exp(-logit)))

    def to_json(self) -> dict[str, Any]:
        """Return the numbers as JSON."""
        return {
            "mean": self.mean.tolist(),
            "scale": self.scale.tolist(),
            "weight": self.weight.tolist(),
            "bias": self.bias,
        }

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> Scorer:
        """Return the scorer `to_json` wrote."""
        return cls(
            mean=np.asarray(payload["mean"], dtype=np.float64),
            scale=np.asarray(payload["scale"], dtype=np.float64),
            weight=np.asarray(payload["weight"], dtype=np.float64),
            bias=float(payload["bias"]),
        )


def average_precision(scores: np.ndarray, targets: np.ndarray) -> float:
    """Return the average precision of `scores` against 0/1 `targets`."""
    if not len(targets) or targets.sum() == 0:
        return float("nan")
    order = np.argsort(-scores)
    hits = targets[order]
    precision = np.cumsum(hits) / np.arange(1, len(hits) + 1)
    return float((precision * hits).sum() / hits.sum())


def out_of_fold(
    features: np.ndarray,
    targets: np.ndarray,
    owners: np.ndarray,
    fit: ProbeFit,
    folds: int = 5,
) -> np.ndarray:
    """Return each row's probability from a probe that never saw its game.

    The games are dealt into `folds` in order of their id, so the folds are
    the same from one run to the next; a probe is fitted on the others for
    each. What it says of the held-out rows is what a new game would get.
    """
    scores = np.zeros(len(targets), dtype=np.float64)
    games = np.unique(owners)
    for fold in range(min(folds, len(games))):
        held = np.isin(owners, games[fold::folds])
        if held.all() or not targets[~held].sum():
            continue
        probe = LinearProbe(features.shape[1], fit)
        probe.fit(features[~held], targets[~held])
        scores[held] = probe.probabilities(features[held])
    return scores


def cheapest_threshold(
    scores: np.ndarray, targets: np.ndarray, miss_cost: float = 1.0
) -> float | None:
    """Return the threshold that costs least on `scores`.

    A false alarm costs one, a miss `miss_cost`: an event the editor must
    find by hand costs more than a wrong one deleted in a click.

    Taken half way between the last kept score and the next, so a new
    example scored like a kept one is kept too. None without a positive.
    """
    positives = float(targets.sum())
    if not positives:
        return None
    order = np.argsort(-scores)
    ranked, hits = scores[order], targets[order]
    kept = np.arange(1, len(ranked) + 1)
    found = np.cumsum(hits)
    # Keeping the first k: the positives after them are missed, the
    # negatives among them are false alarms. Keeping none costs every positive.
    costs = np.concatenate(
        [[miss_cost * positives], miss_cost * (positives - found) + (kept - found)]
    )
    best = int(np.argmin(costs))
    if best == 0:
        return float(min(ranked[0] + 1e-6, 1.0))
    if best == len(ranked):
        return float(ranked[-1])
    return float((ranked[best - 1] + ranked[best]) / 2)
