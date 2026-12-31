# The image of a deployment, from one Dockerfile:
#
#   docker build -t edit-game .     # the backend, the encoders, the front, Caddy
#
# The last stage (`app`) is the one built by default; `backend` is the part of
# it that has no encoders, front or Caddy. See DEPLOYMENT.md and
# docker-compose.yml.

ARG PYTHON_VERSION=3.12
# A static ffmpeg with NVENC, CUDA decoding, SVT-AV1, x264 and x265, of the
# same major version as the development machine's. BtbN keeps only the last
# release branches under `latest`: when this one disappears, take the newer
# name from https://github.com/BtbN/FFmpeg-Builds/releases/tag/latest.
ARG FFMPEG_BUILD=ffmpeg-n9.1-latest-linux64-gpl-9.1

########################################################################
# ffmpeg
########################################################################
FROM debian:bookworm-slim AS ffmpeg
ARG FFMPEG_BUILD
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl xz-utils \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/${FFMPEG_BUILD}.tar.xz" \
        | tar -xJ -C /opt \
    && mv "/opt/${FFMPEG_BUILD}" /opt/ffmpeg

########################################################################
# The backend: Django, the workers, the auto-edit model
########################################################################
FROM python:${PYTHON_VERSION}-slim-bookworm AS backend

# opencv needs libGL and GLib; the overlays need Liberation, looked for
# where Arch puts it; gettext compiles the translations.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libgl1 libglib2.0-0 fonts-liberation gettext procps \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /usr/share/fonts/truetype/liberation /usr/share/fonts/liberation
COPY --from=ghcr.io/astral-sh/uv:0.4.30 /uv /usr/local/bin/uv

# The NVIDIA runtime mounts the driver's libraries: CUDA for torch and
# ffmpeg's decoding, NVENC for its encoding.
ENV NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=compute,video,utility \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_PREFERENCE=only-system \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    VIRTUAL_ENV=/app/.venv \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

# The dependencies first: they change less often than the code.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra deploy --no-install-project

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --extra deploy

# Translations and static files are part of the image.
RUN python manage.py compilemessages -l fr -l de \
    && DJANGO_SECRET_KEY=build python manage.py collectstatic --noinput

# After the dependencies and the code: a new ffmpeg only redoes this layer,
# not the download of torch.
COPY --from=ffmpeg /opt/ffmpeg/bin/ffmpeg /opt/ffmpeg/bin/ffprobe /usr/local/bin/
# ffmpeg is GPL: its licence goes with the binary (THIRD_PARTY_NOTICES.md).
COPY --from=ffmpeg /opt/ffmpeg/LICENSE.txt /usr/share/doc/ffmpeg/LICENSE.txt

# Defaults for a container: everything persistent lives under /data, in
# volumes (DEPLOYMENT.md); the services are started by their own workers.
# (The encoders' weights are in the final image, under /opt/hf-cache.)
ENV DJANGO_DEBUG=0 \
    WORKERS_AUTOSTART=0 \
    DJANGO_STATIC_ROOT=/app/staticfiles \
    DJANGO_MEDIA_ROOT=/data/medias \
    TOURNAMENTS_BASE_DIR=/data/storage/tournois \
    UPLOAD_STAGING_DIR=/data/staging \
    MINIATURE_LOGO_DIR=/data/storage/miniatures/team_logos \
    GAME_AUTOEDIT_CACHE=/data/autoedit-cache \
    YOUTUBE_TOKEN_FILE=/data/secrets/token_youtube_v3.pickle

EXPOSE 8000
ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["web"]

########################################################################
# The encoders of the auto-edit run, downloaded once. A stage of its own,
# which does not depend on the code: a change of the code does not download
# them again.
########################################################################
FROM python:${PYTHON_VERSION}-slim-bookworm AS models
RUN pip install --no-cache-dir "huggingface_hub==0.36.2"
COPY docker/fetch_models.py /fetch_models.py
RUN HF_HOME=/models python /fetch_models.py

########################################################################
# The front, built
########################################################################
FROM node:22-slim AS front
WORKDIR /front
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend/ ./
RUN npx ng build --configuration production

########################################################################
# The image of the deployment: the backend, the weights of the encoders (about
# 2.3 GB, so that it needs no access to Hugging Face), the front, and Caddy,
# which ends HTTPS and serves the front, the static files and the videos
# (docker/Caddyfile). docker/all.sh starts them all; PROXY=0 leaves Caddy out.
########################################################################
FROM backend AS app
# Set by the release (see .github/workflows/release.yml): where the image comes
# from, which links it to its repository in the registry, and its version.
ARG IMAGE_SOURCE=
ARG IMAGE_VERSION=
LABEL org.opencontainers.image.source=$IMAGE_SOURCE \
      org.opencontainers.image.version=$IMAGE_VERSION
COPY --from=models /models /opt/hf-cache
# The run and the splitter, copied into the cache volume at start (docker/seed.sh).
COPY autoedit_seed /opt/autoedit-seed
COPY --from=caddy:2 /usr/bin/caddy /usr/local/bin/caddy
COPY docker/Caddyfile /etc/caddy/Caddyfile
COPY --from=front /front/dist/frontend/browser /srv/front
ENV HF_HOME=/opt/hf-cache \
    HF_HUB_OFFLINE=1 \
    XDG_DATA_HOME=/data/caddy \
    XDG_CONFIG_HOME=/data/caddy/config
EXPOSE 80 443 8000
CMD ["all"]
