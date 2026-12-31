"""EAT, the Efficient Audio Transformer, as a frozen feature extractor.

AST's successor on the same ground: a transformer over a 10 s spectrogram,
fine-tuned on AudioSet, whose labels hold the whistles, crowds and cheering a
point is made of. It was pre-trained the data2vec way — a student imitating a
teacher on heavily masked spectrograms — and tags AudioSet a few points better
than AST at the same size.

Its patches do not overlap: 16 mel frames, 0.16 s, per token. Two passes
0.08 s apart, interleaved, bring that to a step every 0.08 s, finer than the
labels need and close to the pictures' 0.1 s.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import torch

from game_autoedit.config import SAMPLE_RATE
from game_autoedit.data.audio import mid_side

if TYPE_CHECKING:
    from game_autoedit.encoders.base import EncoderSpec

MODEL_NAME = "worstchan/EAT-base_epoch30_finetune_AS2M"
# The repository ships its own model code, run on loading: pinned to the
# commit that was read, so a later push cannot change what runs here.
REVISION = "60d61e8b2e9e5ba3be6860285de80cb7d625ccbb"

# Mel frames per chunk at 100 Hz, as the model was trained on: 10.24 s.
CHUNK_FRAMES = 1024
FRAME_SECONDS = 0.01
MEL_BINS = 128
PATCH = 16
# The spectrogram's normalisation the checkpoint expects.
NORM_MEAN = -4.268
NORM_STD = 4.569
# Interleaved passes, each shifted by a fraction of a patch.
PASSES = 2


class EatEncoder:
    """Frozen EAT producing one embedding every 0.08 s."""

    def __init__(self, spec: EncoderSpec, device: torch.device) -> None:
        """Load the pretrained weights and put them in eval mode."""
        from transformers import AutoModel

        self.spec = spec
        self.device = device
        model = (
            AutoModel.from_pretrained(
                MODEL_NAME, revision=REVISION, trust_remote_code=True
            )
            .eval()
            .to(device)
        )
        self.model = model.half() if spec.half and device.type == "cuda" else model
        self.dtype = next(self.model.parameters()).dtype
        self._dim = int(self.model.config.embed_dim)

    @property
    def rate(self) -> float:
        """Return the embedding rate: a patch per pass, interleaved."""
        return PASSES / (PATCH * FRAME_SECONDS)

    @property
    def dim(self) -> int:
        """Return the embedding width, doubled when mid and side are stacked."""
        return self._dim * 2 if self.spec.stereo else self._dim

    def encode(self, waveform: np.ndarray) -> np.ndarray:
        """Return one embedding per 0.08 s for a whole recording.

        Args:
            waveform: ``(samples,)`` or ``(samples, channels)`` at
                `SAMPLE_RATE`.

        Returns:
            ``(steps, dim)`` float16 embeddings.
        """
        if not self.spec.stereo:
            mono = waveform.mean(axis=1) if waveform.ndim > 1 else waveform
            return self._encode_channel(mono)
        mid, side = mid_side(waveform)
        return np.concatenate(
            [self._encode_channel(mid), self._encode_channel(side)], axis=1
        )

    @torch.no_grad()
    def _encode_channel(self, waveform: np.ndarray) -> np.ndarray:
        """Encode one channel: the spectrogram once, then the passes over it."""
        import torchaudio

        signal = torch.from_numpy(np.ascontiguousarray(waveform, dtype=np.float32))
        signal = signal.to(self.device)
        mel = torchaudio.compliance.kaldi.fbank(
            (signal - signal.mean()).unsqueeze(0),
            htk_compat=True,
            sample_frequency=SAMPLE_RATE,
            use_energy=False,
            window_type="hanning",
            num_mel_bins=MEL_BINS,
            dither=0.0,
            frame_shift=FRAME_SECONDS * 1000,
        )
        mel = (mel - NORM_MEAN) / (NORM_STD * 2)

        shift = PATCH // PASSES
        passes = [self._encode_mel(mel[index * shift :]) for index in range(PASSES)]
        steps = min(len(part) for part in passes)
        # Pass k's token t covers frames from (t * PASSES + k) * shift.
        interleaved = np.stack([part[:steps] for part in passes], axis=1)
        stacked = interleaved.reshape(-1, self._dim)
        wanted = int(np.floor(len(waveform) / SAMPLE_RATE * self.rate))
        if len(stacked) < wanted:
            pad = np.zeros((wanted - len(stacked), self._dim), dtype=np.float16)
            stacked = np.concatenate([stacked, pad])
        return stacked[:wanted]

    def _encode_mel(self, mel: torch.Tensor) -> np.ndarray:
        """Return one embedding per patch of time for a ``(frames, bins)`` mel."""
        count = max(int(np.ceil(mel.shape[0] / CHUNK_FRAMES)), 1)
        padded = torch.zeros(
            count * CHUNK_FRAMES, MEL_BINS, device=mel.device, dtype=mel.dtype
        )
        padded[: mel.shape[0]] = mel
        chunks = padded.reshape(count, 1, CHUNK_FRAMES, MEL_BINS)

        time_steps, freq_steps = CHUNK_FRAMES // PATCH, MEL_BINS // PATCH
        outputs: list[np.ndarray] = []
        for start in range(0, count, self.spec.batch_size):
            batch = chunks[start : start + self.spec.batch_size].to(self.dtype)
            hidden = self.model.extract_features(batch)[:, 1:]
            # Tokens are laid out time-major: frequency varies fastest.
            grid = hidden.reshape(batch.shape[0], time_steps, freq_steps, self._dim)
            outputs.append(grid.mean(dim=2).float().cpu().numpy().astype(np.float16))
        embeddings: np.ndarray = np.concatenate(outputs).reshape(-1, self._dim)
        return embeddings
