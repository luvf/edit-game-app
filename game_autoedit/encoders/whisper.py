"""Whisper's encoder, for what is said rather than what is heard.

AST and EAT know a whistle from a crowd, not a word from another. Yet a point
starts on a count spoken aloud, and a false start is called by voice — "false
start", "Frühstart" — by the referee at the base line and repeated by the
main one. Whisper's encoder was trained to carry speech in many languages
through noise, which is what a field recording is.

Only the encoder runs: no text is decoded, the head reads its states as it
reads the others'. They come at 50 Hz and are averaged four by four, to a
step every 0.08 s, EAT's.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import torch

from game_autoedit.config import SAMPLE_RATE
from game_autoedit.data.audio import mid_side

if TYPE_CHECKING:
    from game_autoedit.encoders.base import EncoderSpec

# large-v3-turbo keeps large-v3's encoder whole; only its decoder was cut.
MODEL_NAME = "openai/whisper-large-v3-turbo"
REVISION = "41f01f3fe87f28c78e2fbf8b568835947dd65ed9"

# Whisper reads 30 s at a time, and gives 1500 states for them.
CHUNK_SECONDS = 30.0
STATES_PER_CHUNK = 1500
POOL = 4


class WhisperEncoder:
    """Frozen Whisper encoder producing one embedding every 0.08 s, mono."""

    def __init__(self, spec: EncoderSpec, device: torch.device) -> None:
        """Load the encoder alone and put it in eval mode."""
        from transformers import WhisperFeatureExtractor, WhisperModel

        self.spec = spec
        self.device = device
        self.features = WhisperFeatureExtractor.from_pretrained(
            MODEL_NAME, revision=REVISION
        )
        encoder = WhisperModel.from_pretrained(MODEL_NAME, revision=REVISION).encoder
        encoder = encoder.eval().to(device)
        # In float32 whatever the spec says: in float16, one step in a hundred
        # drifts from it (cosine under 0.99) over 32 layers, for a pass three
        # times faster — half an hour against an hour and a half.
        self.model = encoder
        self.dtype = next(self.model.parameters()).dtype
        self._dim = int(self.model.config.d_model)

    @property
    def rate(self) -> float:
        """Return the embedding rate: Whisper's 50 Hz, pooled."""
        return STATES_PER_CHUNK / CHUNK_SECONDS / POOL

    @property
    def dim(self) -> int:
        """Return the embedding width."""
        return self._dim

    @torch.no_grad()
    def encode(self, waveform: np.ndarray) -> np.ndarray:
        """Return one embedding per 0.08 s for a whole recording.

        Speech is in the mid channel; the side carries where a sound came
        from, which the sound encoder already reads.

        Args:
            waveform: ``(samples,)`` or ``(samples, channels)`` at
                `SAMPLE_RATE`.

        Returns:
            ``(steps, dim)`` float16 embeddings.
        """
        mono = mid_side(waveform)[0] if waveform.ndim > 1 else waveform
        size = int(CHUNK_SECONDS * SAMPLE_RATE)
        count = max(int(np.ceil(len(mono) / size)), 1)
        chunks = [mono[index * size : (index + 1) * size] for index in range(count)]

        outputs: list[np.ndarray] = []
        for start in range(0, count, self.spec.batch_size):
            batch = self.features(
                chunks[start : start + self.spec.batch_size],
                sampling_rate=SAMPLE_RATE,
                return_tensors="pt",
                device=str(self.device),
            ).input_features.to(self.device, dtype=self.dtype)
            hidden = self.model(batch).last_hidden_state
            pooled = hidden.reshape(
                hidden.shape[0], STATES_PER_CHUNK // POOL, POOL, self._dim
            ).mean(dim=2)
            outputs.append(pooled.float().cpu().numpy().astype(np.float16))

        stacked: np.ndarray = np.concatenate(outputs).reshape(-1, self._dim)
        wanted = int(np.floor(len(mono) / SAMPLE_RATE * self.rate))
        return stacked[:wanted]
