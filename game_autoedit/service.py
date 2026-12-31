"""The one entry point the web application calls.

Everything else in `game_autoedit` is a laboratory: commands that print, a
dashboard, runs that get compared. This module is the opposite — a single
function that takes a game and gives back a cut proposal, so `core` never has
to know how any of it works, and so the day the pipeline changes shape the app
does not move.

The game comes in as a record the application wrote (`core.autoedit`): its
sources already chosen, so nothing here reads the database.

`generate_cut` is called in a subprocess by the render queue, never in the web
process: loading a checkpoint pulls torch and, on a GPU box, holds VRAM for as
long as the process lives. `redecode` is the opposite, and runs in the web
process: a pass of numpy over curves already on disk.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from game_autoedit.config import SAMPLE_RATE, Paths
from game_autoedit.data.audio import build_audio_cache
from game_autoedit.data.catalog import UnusableGameError
from game_autoedit.datasets.targets import CHANNELS
from game_autoedit.eval.events import (
    apply_false_starts,
    carried_replays,
    carried_switches,
    event_overlays,
    switch_times,
)
from game_autoedit.models.false_start import WHISPER_CURVE, FalseStartSpec
from game_autoedit.models.probe import Scorer
from game_autoedit.models.side import WeightProfile, sides_from_logits

# The per-step side curve stored next to the three channels: the logit that
# the point being decided is won on the left of the picture.
SIDE_CURVE = "side_logit"

if TYPE_CHECKING:
    from pathlib import Path

    from game_autoedit.data.catalog import LabeledGame
    from game_autoedit.eval.decode import DecodeSpec


@dataclass(frozen=True)
class ProposalOptions:
    """How to run the model, as opposed to what to run it on.

    Attributes:
        decode_spec: thresholds and rules turning curves into segments. The
            run's tuning (`tune-decode`) when left out.
        device: cuda, cpu… ; the best available when left out.
        snap: place the starts on the drum grid.
    """

    decode_spec: DecodeSpec | None = None
    device: str | None = None
    snap: bool = True


@dataclass(frozen=True)
class Proposal:
    """What a run produced for one game."""

    game_id: int
    run: str
    cut_path: Path
    curves_path: Path
    segments: int
    kept_seconds: float
    review: int

    def summary(self) -> str:
        """Return a one-line report, for a queue item to store as metadata."""
        return (
            f"game {self.game_id} — {self.segments} segments, "
            f"{self.kept_seconds / 60:.1f} min kept, "
            f"{self.review} point(s) to check ({self.run})"
        )


def _ensure_audio(game: LabeledGame, paths: Paths) -> float:
    """Extract this game's audio into the cache if it is not there yet.

    Returns:
        The track duration in seconds.

    Raises:
        UnusableGameError: the sources could not be read.
    """
    paths.ensure()
    for _game, cached, error in build_audio_cache(
        [game], cache_dir=paths.audio, sample_rate=SAMPLE_RATE
    ):
        if error is not None:
            raise UnusableGameError(f"extraction audio impossible : {error}")
        if cached is not None:
            return cached.duration
    raise UnusableGameError("audio extraction failed: no output")


def _derived_from(cached: Path, audio_path: Path) -> bool:
    """Tell whether `cached` was computed from the audio track now on disk.

    The comparison is on mtime, which covers every reason the track may have
    been extracted again -- a forced rebuild, or a game first proposed from its
    rushes and re-extracted from its archive once that exists. Anything derived
    from a track that no longer exists would otherwise be reused forever.
    """
    try:
        return cached.stat().st_mtime >= audio_path.stat().st_mtime
    except OSError:
        return False


def _ensure_embeddings(
    game: LabeledGame, paths: Paths, encoder: str, device: Any
) -> Any:
    """Return the store for `encoder`, encoding this game where it is missing.

    `encoder` may fuse several caches (``ast_ms+dinov2_archive+motion_archive``).
    The sound caches are completed one by one; the picture caches together,
    from one decoding of the video, which is what they cost. An encoder is
    only built when something is missing: loading one costs seconds and a
    slab of VRAM, and a game proposed twice pays it once.

    Raises:
        UnusableGameError: a picture cache is needed and the game has no video.
    """
    from game_autoedit.data.embeddings import FUSION, open_store
    from game_autoedit.encoders.base import is_video_key

    keys = encoder.split(FUSION)
    for key in keys:
        if not is_video_key(key):
            _ensure_sound_embeddings(game, paths, key, device)
    pictures = [key for key in keys if is_video_key(key)]
    if pictures:
        _ensure_pictures(game, paths, pictures, device)
    store = open_store(paths.features, encoder)
    if store is None:
        raise UnusableGameError(f"cache de plongements '{encoder}' introuvable")
    return store


def _ensure_sound_embeddings(
    game: LabeledGame, paths: Paths, key: str, device: Any
) -> None:
    """Encode this game's sound into the cache `key`, unless it is current."""
    import soundfile as sf

    from game_autoedit.data.embeddings import EmbeddingStore
    from game_autoedit.encoders import build_encoder
    from game_autoedit.encoders.base import spec_for_key

    game_id = game.game_id
    # The cache key carries the mid/side suffix; the encoder name does not.
    spec = spec_for_key(key)
    root = paths.embeddings(key)
    store = EmbeddingStore.open(root)
    if (
        store is not None
        and store.has(game_id)
        and _derived_from(store.path(game_id), paths.audio_path(game_id))
    ):
        return

    built = build_encoder(spec, device)
    if store is None:
        store = EmbeddingStore.create(
            root, rate=built.rate, dim=built.dim, encoder=spec.name
        )
    waveform, _ = sf.read(
        str(paths.audio_path(game_id)), dtype="float32", always_2d=spec.stereo
    )
    store.write(game_id, built.encode(waveform))  # type: ignore[union-attr]


#: Pictures per second of a picture cache read before it existed: the
#: archives' at 10, the proxies' (no tag) at 5.
PICTURE_RATE = {"": 5.0}
DEFAULT_PICTURE_RATE = 10.0


def _ensure_pictures(
    game: LabeledGame, paths: Paths, keys: list[str], device: Any
) -> None:
    """Fill the picture caches `keys` for this game, from one decoding.

    Pictures do not come from the extracted audio, so its date says nothing
    about them: they are only built when missing. Read at the rate of the
    cache they go in, so a proposal sees what its run learnt on.
    """
    from game_autoedit.data.embeddings import EmbeddingStore
    from game_autoedit.encoders import build_encoder
    from game_autoedit.encoders.base import spec_for_key
    from game_autoedit.encoders.motion import DIM, lags_for_tag
    from game_autoedit.encoders.pictures import read_pictures

    game_id = game.game_id
    stores = {key: EmbeddingStore.open(paths.embeddings(key)) for key in keys}
    missing = [
        key for key, store in stores.items() if store is None or not store.has(game_id)
    ]
    if not missing:
        return
    if not game.video_sources:
        raise UnusableGameError(f"game {game_id}: no video for the frames")

    specs = {key: spec_for_key(key) for key in keys}
    known = [store.rate for store in stores.values() if store is not None]
    tag = next(iter(specs.values())).tag
    rate = known[0] if known else PICTURE_RATE.get(tag, DEFAULT_PICTURE_RATE)
    encoder = build_encoder(replace(specs[keys[0]], name="dinov2", rate=rate), device)
    motion_tags = [spec.tag for spec in specs.values() if spec.name == "motion"]
    lags = lags_for_tag(motion_tags[0]) if motion_tags else (1,)
    pictures = read_pictures(
        game.video_sources,
        encoder,  # type: ignore[arg-type]
        rate=rate,
        lags=lags,
        trim_start=game.trim_start,
        trim_end=game.trim_end,
    )
    for key in missing:
        is_motion = specs[key].name == "motion"
        store = stores[key] or EmbeddingStore.create(
            paths.embeddings(key),
            rate=rate,
            dim=DIM * len(lags) if is_motion else encoder.dim,
            encoder=specs[key].name,
        )
        store.write(game_id, pictures.motion if is_motion else pictures.embeddings)


def _ensure_envelope(game_id: int, paths: Paths) -> np.ndarray | None:
    """Return this game's onset envelope, computing it if it is not cached."""
    import soundfile as sf

    from game_autoedit.data.beats import (
        envelope_path,
        load_envelope,
        onset_envelope,
        save_envelope,
    )

    audio_path = paths.audio_path(game_id)
    if _derived_from(envelope_path(paths.beats, game_id), audio_path):
        envelope = load_envelope(paths.beats, game_id)
        if envelope is not None:
            return envelope

    if not audio_path.exists():
        return None
    waveform, rate = sf.read(str(audio_path), dtype="float32", always_2d=False)
    if waveform.ndim > 1:
        waveform = waveform.mean(axis=1)
    envelope = onset_envelope(waveform, rate)
    paths.beats.mkdir(parents=True, exist_ok=True)
    save_envelope(paths.beats, game_id, envelope)
    return envelope


@dataclass(frozen=True)
class _Sider:
    """A run's side classifier, bound to one game's embeddings."""

    classifier: Any
    store: Any
    game_id: int

    @property
    def profile(self) -> Any:
        """Return the weighting the classifier was fitted with."""
        return self.classifier.profile

    def logits(self) -> np.ndarray | None:
        """Return the side logit at every step of the game."""
        from game_autoedit.models.side import step_features, step_logits

        if self.classifier.trunk:
            return None
        features = step_features(
            self.store,
            self.game_id,
            sound=self.classifier.sound,
            motion=self.classifier.motion,
        )
        if features is None:
            return None
        return step_logits(self.classifier, features)


@dataclass(frozen=True)
class _Events:
    """A run's event probes, bound to one game's embeddings.

    Each probe is `(probe, spec)`, or None until `train-events` fitted it.
    """

    false_start: Any
    side_switch: Any
    replay: Any
    store: Any


def _predict(
    game: LabeledGame, duration: float, run_name: str, paths: Paths, device: Any
) -> tuple[np.ndarray, np.ndarray, Any, _Events | None]:
    """Run the model over the whole game.

    Returns:
        the probabilities, the centre times, how to ask who won a list of
        segments — None when the run carries no side classifier — and the
        run's event probes, None for a run on waveforms.

    Raises:
        UnusableGameError: the run cannot be loaded or read.
    """
    from game_autoedit.eval.inference import predict_game
    from game_autoedit.eval.whole_game import predict_whole_game
    from game_autoedit.runs import RunNotFoundError, load_run

    try:
        run = load_run(paths.runs / run_name, device)
    except RunNotFoundError as error:
        raise UnusableGameError(str(error)) from error

    if run.on_embeddings:
        encoder = str(run.encoder)
        store = _ensure_embeddings(game, paths, encoder, device)
        probabilities, times = predict_whole_game(
            run.model,
            store,
            game.game_id,
            device,
            receptive_field=run.receptive_field,
        )
        sider = _Sider(run.side, store, game.game_id) if run.side else None
        events = _Events(run.false_start, run.side_switch, run.replay, store)
        return probabilities, times, sider, events

    if run.dataset is None:
        raise UnusableGameError(
            f"run '{run_name}' unreadable: neither an encoder nor a dataset spec"
        )
    probabilities, times = predict_game(
        run.model,
        paths.audio_path(game.game_id),
        duration=duration,
        spec=run.dataset,
        device=device,
        batch_size=8,
    )
    return probabilities, times, None, None


def _cut_payload(
    decoded: Any,
    *,
    duration: float,
    fps: float,
    spec: DecodeSpec,
    model_info: dict[str, Any],
    sides: list[tuple[str, float]] | None = None,
    overlays: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Assemble the cut file a decoding produced.

    Shared by the first proposal and every re-decoding after it, so a cut
    tuned six months later carries exactly the same shape as a fresh one.
    `sides` is what the run's side classifier says about each segment, when
    the run carries one.
    """
    from game_autoedit.eval.report import build_comment, side_guesses

    payload: dict[str, Any] = {
        "points": [
            {
                "in": int(round(segment.start * fps)),
                "out": int(round(segment.end * fps)),
                "point": "nopoint",
            }
            for segment in decoded.segments
        ],
        "overlays": overlays or [],
        "comment": build_comment(
            decoded,
            duration=duration,
            fps=fps,
            decode_spec=spec,
            model_info=model_info,
        ),
    }
    guesses = side_guesses(decoded.segments, sides, fps)
    if guesses:
        payload["comment"]["sides"] = guesses
    return payload


def read_curves(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read a curves file back into the array the decoder expects.

    Returns:
        ``(steps, 3)`` probabilities in channel order, and the centre times.

    Raises:
        UnusableGameError: the file is unreadable or carries no channel.
    """
    try:
        with np.load(path) as archive:
            stored = {name: archive[name] for name in archive.files}
    except (OSError, ValueError, EOFError) as error:
        raise UnusableGameError(f"courbes illisibles : {error}") from error

    missing = [name for name in CHANNELS if name not in stored]
    if missing:
        raise UnusableGameError(
            f"channels missing from the curves: {', '.join(missing)}"
        )

    probabilities = np.stack(
        [np.asarray(stored[name], dtype=np.float32) for name in CHANNELS], axis=1
    )
    times = np.asarray(
        stored.get("times", np.arange(probabilities.shape[0], dtype=np.float32)),
        dtype=np.float64,
    )
    return probabilities, times


def read_side_curve(path: Path) -> np.ndarray | None:
    """Return the per-step side curve stored with the others, if there is one.

    An older proposal, or one from a run with no side classifier, simply has
    none; the cut then comes back without sides rather than with stale ones.
    """
    return _read_extra_curve(path, SIDE_CURVE)


def _read_extra_curve(path: Path, name: str) -> np.ndarray | None:
    """Return a curve stored beside the channels, None when there is none."""
    try:
        with np.load(path) as archive:
            if name not in archive.files:
                return None
            curve: np.ndarray = np.asarray(archive[name], dtype=np.float32)
    except (OSError, ValueError, EOFError):
        return None
    return curve


@dataclass(frozen=True)
class Decoding:
    """A cut re-derived from stored curves, and whether it could be snapped."""

    payload: dict[str, Any]
    segments: int
    snapped: bool


def redecode(
    curves_path: Path,
    *,
    fps: float,
    game_id: int,
    decode_spec: DecodeSpec | None = None,
    paths: Paths | None = None,
    snap: bool = True,
    previous: dict[str, Any] | None = None,
) -> Decoding:
    """Turn stored curves into a cut again, with other thresholds.

    This is the cheap half of the pipeline: no model, no GPU, no audio — a
    pass of numpy over a file that is already on disk. Turning a threshold is
    therefore something a person can do while watching the result, which is
    the whole reason decoding was kept out of the model.

    The sides come along: the classifier is linear, so its curve along the
    game answers for whatever segments this decoding produces, and a point
    keeps its winner when a slider moves its boundaries. The weighting it was
    fitted with travels in the comment, so the curve is read exactly as it
    was written.

    Snapping is the one part that needs more than the curves: the onset
    envelope lives in the disposable cache, and when it has been wiped the
    boundaries are returned unsnapped rather than recomputed here — rebuilding
    it means decoding the archive, which belongs in a queue job. The result
    says which of the two happened.

    Args:
        curves_path: the ``.npz`` attached to the cut.
        fps: the frame rate the cut's points are expressed in.
        game_id: whose onset envelope to look for.
        decode_spec: the thresholds to apply; the measured defaults otherwise.
        paths: the cache to read the envelope from.
        snap: place the starts on the drum grid, when the envelope is there.
        previous: the cut before this decoding. Its model provenance carries
            into the comment, with the false start probe when the proposal
            had one, and its side switches stay when a pause still holds
            them.

    Returns:
        The cut payload, and whether the boundaries were snapped.

    Raises:
        UnusableGameError: the curves cannot be read.
    """
    from game_autoedit.data.beats import load_envelope
    from game_autoedit.eval.decode import DecodeSpec, decode
    from game_autoedit.eval.snap import snap_segments

    paths = paths or Paths()
    spec = decode_spec or DecodeSpec()
    probabilities, times = read_curves(curves_path)
    side_logits = read_side_curve(curves_path)

    previous = previous or {}
    model_info = dict((previous.get("comment") or {}).get("model") or {})
    decoded = decode(probabilities, times, spec)
    false_starts: list[float] = []
    probe = model_info.get("false_start")
    if probe:
        false_starts = apply_false_starts(
            decoded,
            probabilities,
            times,
            Scorer.from_json(probe["scorer"]),
            FalseStartSpec.from_json(probe.get("spec")),
            _read_extra_curve(curves_path, WHISPER_CURVE),
        )
    snapped = False
    if snap:
        envelope = load_envelope(paths.beats, game_id)
        if envelope is not None:
            decoded.segments, _ = snap_segments(decoded.segments, envelope, spec)
            snapped = True
    switches = carried_switches(previous.get("overlays") or [], decoded.segments, fps)
    replays = carried_replays(previous.get("overlays") or [], decoded.segments, fps)

    hop = float(times[1] - times[0]) if len(times) > 1 else 0.0
    duration = float(times[-1]) + hop / 2 if times.size else 0.0
    payload = _cut_payload(
        decoded,
        duration=duration,
        fps=fps,
        spec=spec,
        model_info={**model_info, "redecoded": True, "snapped": snapped},
        sides=sides_from_logits(
            side_logits,
            times,
            decoded.segments,
            WeightProfile.from_json(model_info.get("side_profile")),
        )
        if side_logits is not None
        else None,
        overlays=event_overlays(false_starts, switches, fps, replays),
    )
    payload["comment"]["curves_file"] = curves_path.name
    payload["comment"]["curves_hop"] = hop
    return Decoding(payload=payload, segments=len(decoded.segments), snapped=snapped)


def _false_start_whisper(
    store: Any, game_id: int, spec: FalseStartSpec, times: np.ndarray
) -> np.ndarray | None:
    """Return the game's Whisper on the false start probe's axes, at `times`.

    None when the probe reads no Whisper, or the run's store has none.
    """
    from game_autoedit.models.cues import WHISPER, projected_curve, source_store

    whisper = source_store(store, WHISPER)
    if spec.projection is None or whisper is None:
        return None
    return projected_curve(whisper, game_id, spec.projection, times)


@dataclass(frozen=True)
class _PauseEvents:
    """Where the run's probes place side switches and replays, in seconds."""

    switches: list[float]
    replays: list[float]
    replay_length: int = 300


def _pause_events(
    game: LabeledGame, segments: list[Any], events: _Events | None
) -> _PauseEvents:
    """Ask the run's pause probes about every pause between `segments`.

    A pause is a switch or a replay, not both: both are long, and the two
    probes may each find theirs in it. It goes to the surer of the two.
    """
    if events is None:
        return _PauseEvents([], [])
    from game_autoedit.models.pauses import pause_features
    from game_autoedit.models.replay import choose_replays
    from game_autoedit.models.side_switch import choose_switches, match_format

    pauses = max(len(segments) - 1, 0)
    replay_odds = np.zeros(pauses, dtype=np.float32)
    switch_odds = np.zeros(pauses, dtype=np.float32)
    replays: list[int] = []
    length = 300
    if events.replay is not None:
        probe, spec = events.replay
        features = pause_features(events.store, game.game_id, segments, spec.projection)
        if features is not None:
            replay_odds = probe.probabilities(features)
            replays = choose_replays(replay_odds, spec.threshold)
        length = spec.length
    switches: list[int] = []
    if events.side_switch is not None:
        probe, spec = events.side_switch
        features = pause_features(events.store, game.game_id, segments, spec.projection)
        if features is not None:
            switch_odds = probe.probabilities(features)
            switches = choose_switches(
                switch_odds,
                match_format(game.win_condition, game.name),
                spec.threshold,
                excluded=[i for i in replays if replay_odds[i] >= switch_odds[i]],
            )
    replays = [i for i in replays if i not in switches]
    return _PauseEvents(
        switch_times(segments, switches), switch_times(segments, replays), length
    )


def generate_cut(
    game: LabeledGame,
    *,
    run: str,
    out_dir: Path,
    paths: Paths | None = None,
    options: ProposalOptions | None = None,
) -> Proposal:
    """Propose a cut for one game, and write it next to its curves.

    Everything the model needs is built on demand: a game that has never been
    seen costs its audio extraction and one encoder pass, a game already in
    the cache costs neither.

    Args:
        game: the game to propose a cut for, its sources resolved; its
            `cut_id` is the cut the proposal belongs to, recorded in the
            comment.
        run: name of the training run to use.
        out_dir: where the cut file and the curves are written.
        paths: the cache to read and write; the default cache otherwise.
        options: how to run the model; the measured defaults otherwise.

    Returns:
        What was produced, and where.

    Raises:
        UnusableGameError: the game's audio cannot be extracted, or the run
            cannot be read.
    """
    from game_autoedit.eval.decode import decode
    from game_autoedit.eval.snap import snap_segments
    from game_autoedit.runs import load_decode_spec, resolve_device

    paths = paths or Paths()
    options = options or ProposalOptions()
    spec = options.decode_spec or load_decode_spec(paths.runs / run)
    game_id = game.game_id

    duration = _ensure_audio(game, paths)
    device = resolve_device(options.device)
    probabilities, times, sider, events = _predict(game, duration, run, paths, device)
    # One curve along the game rather than an answer per segment: the sides
    # then survive a re-decode with other thresholds, which reads it back.
    side_logits = sider.logits() if sider is not None else None
    profile = sider.profile if sider is not None else None

    decoded = decode(probabilities, times, spec)
    false_starts: list[float] = []
    false_start_info: dict[str, Any] = {}
    false_start_whisper = None
    if events is not None and events.false_start is not None:
        probe, false_start_spec = events.false_start
        scorer = Scorer.of(probe)
        false_start_whisper = _false_start_whisper(
            events.store, game_id, false_start_spec, times
        )
        false_starts = apply_false_starts(
            decoded,
            probabilities,
            times,
            scorer,
            false_start_spec,
            false_start_whisper,
        )
        # The probe travels with the cut, so a re-decode asks it again.
        false_start_info = {
            "false_start": {
                "scorer": scorer.to_json(),
                "spec": false_start_spec.to_json(),
            }
        }
    if options.snap:
        envelope = _ensure_envelope(game_id, paths)
        if envelope is not None:
            decoded.segments, _ = snap_segments(decoded.segments, envelope, spec)

    sides = (
        sides_from_logits(side_logits, times, decoded.segments, profile)
        if side_logits is not None
        else None
    )
    pause_events = _pause_events(game, decoded.segments, events)

    fps = game.fps
    payload = _cut_payload(
        decoded,
        duration=duration,
        fps=fps,
        spec=spec,
        model_info={
            "run": run,
            "cut_id": game.cut_id or None,
            "quality": game.quality,
            # The curve alone is not enough to read the sides again: it has to
            # be weighted exactly as the classifier was fitted.
            **({"side_profile": sider.profile.to_json()} if sider else {}),
            **false_start_info,
        },
        sides=sides,
        overlays=event_overlays(
            false_starts,
            pause_events.switches,
            fps,
            pause_events.replays,
            pause_events.replay_length,
        ),
    )
    comment = payload["comment"]

    out_dir.mkdir(parents=True, exist_ok=True)
    curves_path = out_dir / f"game_{game_id}_curves.npz"
    curves: dict[str, Any] = {
        name: probabilities[:, index].astype(np.float32)
        for index, name in enumerate(CHANNELS)
    }
    if side_logits is not None:
        curves[SIDE_CURVE] = side_logits.astype(np.float32)
    # What the false start probe hears, so a re-decode hears it too.
    if false_start_whisper is not None:
        curves[WHISPER_CURVE] = false_start_whisper.astype(np.float32)
    curves["times"] = times.astype(np.float32)
    np.savez_compressed(curves_path, **curves)
    comment["curves_file"] = curves_path.name
    comment["curves_hop"] = float(times[1] - times[0]) if len(times) > 1 else 0.0

    cut_path = out_dir / f"game_{game_id}_cut.json"
    cut_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))

    return Proposal(
        game_id=game_id,
        run=run,
        cut_path=cut_path,
        curves_path=curves_path,
        segments=len(decoded.segments),
        kept_seconds=float(comment["stats"]["kept"]),
        review=len(comment["review"]),
    )
