# game_autoedit

Proposes the cut of a game from its videos: where each point starts and ends, who won it, and the false starts, side
switches and replays in between. The application calls it through one module, `service.py`.

**This repository holds what runs a model, not the models nor how they are trained.** Without a model, everything else
in the application works; a proposal asked for ends in an error saying that the run is missing.

## How a proposal is made

1. **Encoders** (`encoders/`), frozen and public: EAT and Whisper for the sound, DINOv2 for the pictures, plus a
   measure of the motion. What they return is cached per game.
2. **The tagger** (`models/head.py`) reads them together and gives, every 80 ms, three curves: a point starts here,
   a point ends here, a point is being played.
3. **Decoding** (`eval/decode.py`) turns the curves into segments, with thresholds one can turn from the editor
   without running the model again. The starts are then placed on the beat of the drum (`eval/snap.py`).
4. **The events** (`models/`): who won each point, false starts, side switches, replays.

`splitter.py` finds the games in the takes of an SD card.

## Giving it a model

The cache (`GAME_AUTOEDIT_CACHE`) holds the models:

```
runs/<name>/best.pt, run.json, decode.json, side.pt…    # AUTOEDIT_RUN names the run in use
splitter/model.joblib
```

In the Docker image, mount such a folder on `/opt/autoedit-seed`: `docker/seed.sh` copies what the cache lacks when
the container starts.
