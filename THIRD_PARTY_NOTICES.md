# Third-party software in the image

## Models

The weights of the encoders are downloaded when the image is built
(`docker/fetch_models.py`), at the revisions pinned there, and kept under
`/opt/hf-cache` with the licence files their repositories carry.

| Model | Revision | Licence | Source |
|---|---|---|---|
| DINOv2 base (`facebook/dinov2-base`) | `f9e44c81` | Apache 2.0 | https://huggingface.co/facebook/dinov2-base |
| EAT base, fine-tuned on AudioSet (`worstchan/EAT-base_epoch30_finetune_AS2M`) | `60d61e8b` | MIT | https://huggingface.co/worstchan/EAT-base_epoch30_finetune_AS2M |
| Whisper large-v3-turbo (`openai/whisper-large-v3-turbo`) | `41f01f3f` | MIT | https://huggingface.co/openai/whisper-large-v3-turbo |

The licences are those the model cards declare. EAT was fine-tuned on
AudioSet, whose audio comes from YouTube under its own terms; the model
licence does not restrict commercial use.

The Python libraries keep their own licences, in their packages.

## ffmpeg and ffprobe

The image carries a static build of FFmpeg n9.1 made by BtbN
(<https://github.com/BtbN/FFmpeg-Builds>), configured with `--enable-gpl
--enable-version3`: it links GPL libraries (x264, x265 and others), so the
binaries are under the **GNU General Public License, version 3**. The text is
in the image, at `/usr/share/doc/ffmpeg/LICENSE.txt`.

`ffmpeg` and `ffprobe` are separate programs, which this application runs as
subprocesses: they are not part of its code, and its licence is not theirs.

The source of the build is public: FFmpeg's, at <https://ffmpeg.org/download.html>
(tag `n9.1`; the build is 36 commits after it, `6a99270c64`), and the recipe and
patches of the build, at the repository above. The same source is available on
request from the distributor of this image.

## Typefaces

Anton (`jugger_video_manipulation/fonts/Anton-Regular.ttf`,
<https://github.com/googlefonts/AntonFont>) is under the SIL Open Font License
1.1, in `OFL.txt` beside it. The Liberation fonts, from Debian, are under the
same licence.

## Libraries under the LGPL

`psycopg` and `psycopg-binary` (LGPL-3.0, <https://github.com/psycopg/psycopg>)
and `soxr` (LGPL-2.1 or later, <https://github.com/dofuuz/python-soxr>) are
installed as Python packages, in `/app/.venv`, and may be replaced by another
version of the same package.

The other Python libraries keep their own licences, in their packages.
