"""Reading back what a training run produced."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import torch

from game_autoedit.datasets.dataset import DatasetSpec
from game_autoedit.datasets.targets import TargetSpec
from game_autoedit.datasets.windows import SamplingSpec, WindowSpec
from game_autoedit.models.tcn import BackboneSpec, ModelSpec, build_model

if TYPE_CHECKING:
    from pathlib import Path

    from torch import nn


# The side classifier a run carries, fitted separately by `train-side`.
SIDE_FILE = "side.pt"

# The probes for the rarer events, fitted separately by `train-events`.
FALSE_START_FILE = "false_start.pt"
SIDE_SWITCH_FILE = "side_switch.pt"
REPLAY_FILE = "replay.pt"

# The decoding thresholds `tune-decode` settled on for this run. Every
# proposal starts from them; without the file, the decoder's defaults.
DECODE_FILE = "decode.json"

# The games a run was trained and validated on, with their labels as they
# stood: the cuts keep being corrected, and a run must still say what it saw.
DATASET_FILE = "dataset.json"


class RunNotFoundError(FileNotFoundError):
    """Raised when a run directory holds no usable checkpoint."""


def _dataset_spec(payload: dict[str, Any]) -> DatasetSpec:
    """Rebuild the dataset spec stored in a run's config."""
    raw = payload.get("dataset", {})
    window = WindowSpec(**raw.get("window", {}))
    sampling = SamplingSpec(**raw.get("sampling", {}))
    target_raw = dict(raw.get("target", {}))
    target = TargetSpec(**target_raw)
    return DatasetSpec(
        window=window,
        sampling=sampling,
        target=target,
        sample_rate=int(raw.get("sample_rate", DatasetSpec().sample_rate)),
    )


def _model_spec(payload: dict[str, Any]) -> ModelSpec:
    """Rebuild the model spec stored in a run's config."""
    raw = payload.get("model", {})
    backbone_raw = dict(raw.get("backbone", {}))
    for key in ("downsample", "dilations"):
        if key in backbone_raw:
            backbone_raw[key] = tuple(backbone_raw[key])
    return ModelSpec(
        backbone=BackboneSpec(**backbone_raw),
        frontend=raw.get("frontend", "logmel"),
    )


@dataclass
class LoadedRun:
    """A trained run, ready to predict.

    `encoder` names the frozen encoder when the run trained a head on cached
    embeddings; it is None for the end-to-end model, which reads waveforms.
    `side` is the separate classifier of who won a point, fitted afterwards by
    `train-side`; it is None until one has been.
    """

    model: nn.Module
    payload: dict[str, Any]
    encoder: str | None
    dataset: DatasetSpec | None = None
    receptive_field: int = 1024
    side: Any = None
    #: `(probe, FalseStartSpec)`, `(probe, SwitchSpec)` and
    #: `(probe, ReplaySpec)`, once fitted.
    false_start: Any = None
    side_switch: Any = None
    replay: Any = None
    #: The decoding to propose with: tuned for this run, or the defaults.
    decode: Any = None

    @property
    def on_embeddings(self) -> bool:
        """Tell whether this run predicts from cached embeddings."""
        return self.encoder is not None


def _read_checkpoint(run_dir: Path, device: torch.device) -> dict[str, Any]:
    """Load a run's checkpoint and its stored configuration.

    Raises:
        RunNotFoundError: if the checkpoint is missing.
    """
    checkpoint_path = run_dir / "best.pt"
    if not checkpoint_path.exists():
        raise RunNotFoundError(f"no checkpoint in {run_dir}")

    checkpoint: dict[str, Any] = torch.load(
        checkpoint_path, map_location=device, weights_only=False
    )
    if not checkpoint.get("run") and (run_dir / "run.json").exists():
        checkpoint["run"] = json.loads((run_dir / "run.json").read_text())
    return checkpoint


def load_run(run_dir: Path, device: torch.device) -> LoadedRun:
    """Load a trained model, whichever of the two paths produced it.

    Args:
        run_dir: the run directory holding ``best.pt``.
        device: where to place the model.

    Returns:
        The model in eval mode plus what is needed to feed it.
    """
    checkpoint = _read_checkpoint(run_dir, device)
    payload = checkpoint.get("run", {})
    encoder = payload.get("encoder")

    if encoder:
        from dataclasses import fields

        from game_autoedit.models.head import EmbeddingTagger, HeadSpec

        FIELDS = {field.name for field in fields(HeadSpec)}  # noqa: N806

        raw = dict(payload.get("model", {}))
        for key in ("dilations", "side_span", "video_span"):
            if raw.get(key) is not None:
                raw[key] = tuple(raw[key])
        if raw.get("sources") is not None:
            raw["sources"] = tuple(tuple(span) for span in raw["sources"])
        # Runs trained while the side was a channel of the tagger carry keys
        # the head no longer has.
        raw = {key: value for key, value in raw.items() if key in FIELDS}
        head = HeadSpec(**raw)
        # A gated head projects each source itself: its input is as wide as
        # the last source reaches.
        input_dim = (
            max(end for _, end in head.sources)
            if head.sources
            else checkpoint["model"]["project.weight"].shape[1]
        )
        model: nn.Module = EmbeddingTagger(int(input_dim), head).to(device)
        model.load_state_dict(checkpoint["model"])
        model.eval()
        return LoadedRun(
            model=model,
            payload=payload,
            encoder=str(encoder),
            receptive_field=head.receptive_field(),
            side=load_side_classifier(run_dir, device),
            false_start=_tuned_false_start(
                load_event_probe(run_dir, FALSE_START_FILE, device), run_dir
            ),
            side_switch=load_event_probe(run_dir, SIDE_SWITCH_FILE, device),
            replay=load_event_probe(run_dir, REPLAY_FILE, device),
            decode=load_decode_spec(run_dir),
        )

    dataset_spec = _dataset_spec(payload)
    waveform_model = build_model(_model_spec(payload)).to(device)
    waveform_model.load_state_dict(checkpoint["model"])
    waveform_model.eval()
    # Inference always walks the game end to end, whatever the run trained on.
    dataset_spec = replace(
        dataset_spec, sampling=replace(dataset_spec.sampling, strategy="dense")
    )
    return LoadedRun(
        model=waveform_model, payload=payload, encoder=None, dataset=dataset_spec
    )


def load_side_classifier(run_dir: Path, device: torch.device) -> Any:
    """Return the side classifier fitted for this run, or None."""
    path = run_dir / SIDE_FILE
    if not path.exists():
        return None

    from game_autoedit.models.side import SideClassifier

    return SideClassifier.load(path, device)


def _read_tuning(run_dir: Path) -> dict[str, Any]:
    """Return what `tune-decode` wrote for this run, empty when it has not."""
    path = run_dir / DECODE_FILE
    if not path.exists():
        return {}
    try:
        payload: dict[str, Any] = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return payload


def load_decode_spec(run_dir: Path) -> Any:
    """Return the decoding tuned for this run, or the decoder's defaults."""
    from game_autoedit.eval.decode import DecodeSpec

    return DecodeSpec.from_json(_read_tuning(run_dir).get("decode"))


def _tuned_false_start(probe: Any, run_dir: Path) -> Any:
    """Return the false start probe with the threshold tuned for this run.

    A probe whose threshold was cross-validated when fitted keeps it: a
    search on the validation games has a handful of false starts to go on.
    """
    threshold = _read_tuning(run_dir).get("false_start_threshold")
    if probe is None or threshold is None:
        return probe
    model, spec = probe
    if spec.tuned:
        return probe
    return model, replace(spec, threshold=float(threshold))


def load_event_probe(run_dir: Path, name: str, device: torch.device) -> Any:
    """Return a run's event probe and its spec, or None until one is fitted.

    The spec gets back its Whisper axes, saved beside it. A pause probe that
    does not list the readings it was fitted on predates them, and reads the
    score: it is left out rather than fed readings it never saw.
    """
    path = run_dir / name
    if not path.exists():
        return None

    from game_autoedit.models.cues import Projection
    from game_autoedit.models.false_start import FalseStartSpec
    from game_autoedit.models.pauses import feature_names
    from game_autoedit.models.probe import LinearProbe
    from game_autoedit.models.replay import ReplaySpec
    from game_autoedit.models.side_switch import SwitchSpec

    probe, extra = LinearProbe.load(path, device)
    spec_type: Any = {
        FALSE_START_FILE: FalseStartSpec,
        SIDE_SWITCH_FILE: SwitchSpec,
        REPLAY_FILE: ReplaySpec,
    }[name]
    spec = spec_type.from_json(extra.get("spec"))
    projection = Projection.from_json(extra.get("projection"))
    spec = replace(spec, projection=projection)
    if name != FALSE_START_FILE and spec.features != feature_names(
        projection.axes if projection else 0,
        projection.cue if projection else "whisper",
    ):
        return None
    return probe, spec


#: Share of the graphics card a process may take, as a number between 0 and 1.
#: The same card draws the desktop: a long job that fills it leaves the screen
#: no memory to rebuild a frame in (a monitor waking up was enough to freeze the
#: machine on 2026-11-28), so the unattended scripts set it.
VRAM_FRACTION_ENV = "GAME_AUTOEDIT_VRAM_FRACTION"


def resolve_device(name: str | None) -> torch.device:
    """Return the device to run on, defaulting to CUDA when available.

    On CUDA, `GAME_AUTOEDIT_VRAM_FRACTION` caps what this process may allocate:
    past it, PyTorch raises an out-of-memory error in the job rather than
    taking the screen's memory.
    """
    device = torch.device(name) if name else None
    if device is None:
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    fraction = os.environ.get(VRAM_FRACTION_ENV)
    if fraction and device.type == "cuda" and torch.cuda.is_available():
        torch.cuda.set_per_process_memory_fraction(
            float(fraction), device.index if device.index is not None else 0
        )
    return device
