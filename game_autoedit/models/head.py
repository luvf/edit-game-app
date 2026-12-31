"""The trainable head over frozen embeddings.

This is the whole learned part of the two-stage model. The encoder already
knows what a whistle and a crowd sound like; the head only has to decide, given
a minute of that description around an instant, whether a point starts, ends,
or is running. It is deliberately small: with 114 games, capacity is the enemy.

It is fully convolutional, so the very same weights run on a 60 s training
window and on a two-hour game in one pass, with no windowing and no blending.
"""

from __future__ import annotations

from dataclasses import dataclass

import torch
import torch.nn.functional as F  # noqa: N812
from torch import nn

from game_autoedit.datasets.targets import CHANNELS


@dataclass(frozen=True)
class HeadSpec:
    """Shape of the temporal head.

    Attributes:
        channels: width of the residual stack. Small on purpose.
        dilations: one residual block each; the receptive field doubles per
            entry, so eight blocks reach roughly two minutes at 10 Hz.
        dropout: applied inside each block and on the input projection.
        input_dropout: drops whole embedding dimensions, which stops the head
            from leaning on a handful of encoder features.
        side_dropout: probability of zeroing the second half of the input for
            a whole window during training. With mid/side embeddings that half
            is the spatial channel, and five of the archived tournaments are
            dual mono where it is silence anyway. Without this the head would
            learn to depend on a cue that is simply absent on those, and do
            worse there than it does today.
        side_span: the ``[start, end)`` features `side_dropout` acts on. None
            is the second half of the input, which is where it sits when the
            input is a mid/side audio cache alone.
        video_span: the ``[start, end)`` features coming from pictures, when
            the input fuses sound and image.
        video_dropout: probability of zeroing `video_span` for a whole window
            during training, so the sound keeps its say and the head does not
            hand everything to the picture.
        sources: the ``[start, end)`` features of each source, when the head
            weighs them (see `SourceGate`): sound, its side channel, speech,
            pictures, motion. None reads the input as one block, as runs
            trained before the gate did.
        source_channels: the width each source is projected to before the
            gate weighs it.
        gate_context: the steps the gate looks at around an instant to weigh
            the sources there.
    """

    channels: int = 128
    dilations: tuple[int, ...] = (1, 2, 4, 8, 16, 32, 64, 128)
    dropout: float = 0.2
    input_dropout: float = 0.1
    side_dropout: float = 0.25
    side_span: tuple[int, int] | None = None
    video_span: tuple[int, int] | None = None
    video_dropout: float = 0.0
    sources: tuple[tuple[int, int], ...] | None = None
    source_channels: int = 64
    gate_context: int = 9

    def receptive_field(self, kernel: int = 3) -> int:
        """Return the receptive field, in embedding steps."""
        return 1 + sum(2 * (kernel - 1) * dilation for dilation in self.dilations)


class ChannelNorm(nn.Module):
    """Layer normalisation over the channels of each instant, alone.

    Normalising over time as well — which is what GroupNorm on a (B, C, T)
    tensor does — makes the statistics depend on the sequence length, so a head
    trained on one-minute windows would see a different distribution when run
    over a whole game. Normalising each instant independently keeps the network
    translation-equivariant, which is what lets the same weights run on any
    length and give the same answer.
    """

    def __init__(self, channels: int) -> None:
        """Build the norm for `channels` features."""
        super().__init__()
        self.norm = nn.LayerNorm(channels)

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        """Normalise ``(batch, channels, steps)`` over the channel axis."""
        normalised: torch.Tensor = self.norm(features.transpose(1, 2)).transpose(1, 2)
        return normalised


class ResidualBlock(nn.Module):
    """Two dilated convolutions with a residual connection."""

    def __init__(self, channels: int, dilation: int, dropout: float) -> None:
        """Build a block at the given dilation."""
        super().__init__()
        self.conv1 = nn.Conv1d(
            channels, channels, kernel_size=3, padding=dilation, dilation=dilation
        )
        self.norm1 = ChannelNorm(channels)
        self.conv2 = nn.Conv1d(
            channels, channels, kernel_size=3, padding=dilation, dilation=dilation
        )
        self.norm2 = ChannelNorm(channels)
        self.dropout = nn.Dropout(dropout)

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        """Apply the block to ``(batch, channels, steps)``."""
        residual = features
        features = F.gelu(self.norm1(self.conv1(features)))
        features = self.dropout(features)
        features = self.norm2(self.conv2(features))
        return F.gelu(features + residual)


class SourceGate(nn.Module):
    """Weighs the sources at every instant, by how much each is worth there.

    Each source is projected and normalised on its own, so a 14-wide motion
    reading weighs as much as a 3072-wide picture embedding to begin with.
    A small convolution then looks at them all over a second or so and gives
    each a weight, the weights summing to one: the sound where the camera is
    blocked, the pictures where the next field drowns the sound, the speech
    when a referee calls a false start.

    A source that is all zeros at an instant — dropped for the window during
    training, or absent, like the pictures of a game without video — gets no
    weight there: the others share it.
    """

    def __init__(self, spec: HeadSpec) -> None:
        """Build one projection per source, and the gate over them."""
        super().__init__()
        assert spec.sources is not None
        self.sources = spec.sources
        width = spec.source_channels
        self.projections = nn.ModuleList(
            nn.Conv1d(end - start, width, kernel_size=1) for start, end in self.sources
        )
        self.norms = nn.ModuleList(ChannelNorm(width) for _ in self.sources)
        self.gate = nn.Sequential(
            nn.Conv1d(
                width * len(self.sources),
                width,
                kernel_size=spec.gate_context,
                padding=spec.gate_context // 2,
            ),
            nn.GELU(),
            nn.Conv1d(width, len(self.sources), kernel_size=1),
        )

    @property
    def output_dim(self) -> int:
        """Return the width of the weighed sources, side by side."""
        return int(self.projections[0].out_channels) * len(self.sources)

    def weights(self, embeddings: torch.Tensor) -> torch.Tensor:
        """Return ``(batch, sources, steps)`` weights for ``(batch, dim, steps)``."""
        return self._weigh(embeddings)[1]

    def forward(self, embeddings: torch.Tensor) -> torch.Tensor:
        """Return the weighed sources, ``(batch, output_dim, steps)``."""
        return self._weigh(embeddings)[0]

    def _weigh(self, embeddings: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        parts, present = [], []
        for (start, end), project, norm in zip(
            self.sources, self.projections, self.norms, strict=True
        ):
            source = embeddings[:, start:end]
            present.append(source.ne(0).any(dim=1))
            parts.append(F.gelu(norm(project(source))))
        logits = self.gate(torch.cat(parts, dim=1))
        available = torch.stack(present, dim=1)
        logits = logits.masked_fill(~available, float("-inf"))
        # Where nothing is there at all, past a game's end, weigh evenly.
        logits = logits.masked_fill(~available.any(dim=1, keepdim=True), 0.0)
        weights = torch.softmax(logits.float(), dim=1).to(embeddings.dtype)
        # Scaled so that even weights leave each source as it is.
        count = len(self.sources)
        weighed = [
            part * weights[:, index : index + 1] * count
            for index, part in enumerate(parts)
        ]
        return torch.cat(weighed, dim=1), weights


class EmbeddingTagger(nn.Module):
    """Predicts the three channel logits for every embedding step.

    Who won a point is *not* one of them: it is a separate classifier, for the
    reasons `game_autoedit.models.side` gives.
    """

    def __init__(self, input_dim: int, spec: HeadSpec | None = None) -> None:
        """Build the projection and the dilated stack."""
        super().__init__()
        self.spec = spec or HeadSpec()
        self.input_dim = input_dim

        self.input_dropout = nn.Dropout(self.spec.input_dropout)
        self.side_span = self.spec.side_span or (input_dim // 2, input_dim)
        self.gate = SourceGate(self.spec) if self.spec.sources else None
        projected = self.gate.output_dim if self.gate else input_dim
        self.project = nn.Conv1d(projected, self.spec.channels, kernel_size=1)
        self.project_norm = ChannelNorm(self.spec.channels)
        self.blocks = nn.Sequential(
            *[
                ResidualBlock(self.spec.channels, dilation, self.spec.dropout)
                for dilation in self.spec.dilations
            ]
        )
        self.head = nn.Conv1d(self.spec.channels, len(CHANNELS), kernel_size=1)

    def _drop_side(self, embeddings: torch.Tensor) -> torch.Tensor:
        """Zero the audio's spatial channel in some windows, in training only."""
        return self._drop_span(embeddings, self.side_span, self.spec.side_dropout)

    def _drop_span(
        self, embeddings: torch.Tensor, span: tuple[int, int] | None, rate: float
    ) -> torch.Tensor:
        """Zero `span` for a share `rate` of the windows, during training only."""
        if not self.training or rate <= 0 or span is None:
            return embeddings

        keep = torch.rand(embeddings.shape[0], 1, 1, device=embeddings.device) >= rate
        mask = torch.ones_like(embeddings)
        mask[:, :, span[0] : span[1]] = keep.to(embeddings.dtype)
        return embeddings * mask

    def forward(self, embeddings: torch.Tensor) -> torch.Tensor:
        """Predict channel logits for a batch of embedding sequences.

        Args:
            embeddings: ``(batch, steps, input_dim)``.

        Returns:
            ``(batch, steps, len(CHANNELS))`` logits, one per input step.
        """
        return self.trunk(embeddings)[1]

    def trunk(self, embeddings: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        """Return the last block's features and the logits, step by step.

        The features are what the head knows about each instant once the
        sources are fused and the context read: what a classifier set on top
        of the head (the side of a point) can lean on.

        Returns:
            ``(batch, steps, channels)`` features and ``(batch, steps,
            len(CHANNELS))`` logits.
        """
        embeddings = self._drop_side(embeddings)
        embeddings = self._drop_span(
            embeddings, self.spec.video_span, self.spec.video_dropout
        )
        features = self.input_dropout(embeddings).transpose(1, 2)
        if self.gate is not None:
            features = self.gate(features)
        features = F.gelu(self.project_norm(self.project(features)))
        features = self.blocks(features)
        logits: torch.Tensor = self.head(features).transpose(1, 2)
        return features.transpose(1, 2), logits

    def source_weights(self, embeddings: torch.Tensor) -> torch.Tensor | None:
        """Return the gate's ``(batch, steps, sources)`` weights, or None.

        What the head listened to, instant by instant, to plot along a game.
        """
        if self.gate is None:
            return None
        weights = self.gate.weights(embeddings.transpose(1, 2))
        return weights.transpose(1, 2)
