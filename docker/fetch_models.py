"""Download the encoders of the auto-edit run (`fusion_v4`) from Hugging Face.

Run when the image is built, into the folder given as `HF_HOME`: the
weights are part of the image, nothing is downloaded when a worker starts.
It stands alone (it needs `huggingface_hub` only) so that its layer of the
image does not depend on the code, and is not downloaded again at each change
of it. `tests/game_autoedit/test_fetch_models.py` keeps the list below in
step with the encoders.

    HF_HOME=/models python docker/fetch_models.py
"""

from __future__ import annotations

from huggingface_hub import snapshot_download

#: (repository, revision, files wanted). Only what the encoders read: a
#: repository also holds other formats of the weights, some of them heavy.
MODELS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "facebook/dinov2-base",
        "f9e44c814b77203eaa57a6bdbbd535f21ede1415",
        ("*.json", "model.safetensors"),
    ),
    (
        "worstchan/EAT-base_epoch30_finetune_AS2M",
        "60d61e8b2e9e5ba3be6860285de80cb7d625ccbb",
        ("*.json", "*.py", "model.safetensors"),
    ),
    (
        "openai/whisper-large-v3-turbo",
        "41f01f3fe87f28c78e2fbf8b568835947dd65ed9",
        ("*.json", "model.safetensors"),
    ),
)


def main() -> None:
    """Download every model."""
    for repository, revision, patterns in MODELS:
        print(f"{repository} @ {revision[:8]}", flush=True)
        snapshot_download(repository, revision=revision, allow_patterns=list(patterns))


if __name__ == "__main__":
    main()
