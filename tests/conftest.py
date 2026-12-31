"""Shared pytest fixtures: filesystem isolation and common model factories."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from model_bakery import baker

LOCALE = Path(__file__).resolve().parent.parent / "locale"


def pytest_sessionstart(session):
    """Compile the translations when a .mo is missing or older than its .po.

    The .mo files are not in git: a fresh clone answers in English only until
    `make compilemessages`, and the tests of the other languages would fail.
    """
    _ = session
    for po in LOCALE.glob("*/LC_MESSAGES/django.po"):
        mo = po.with_suffix(".mo")
        if not mo.exists() or mo.stat().st_mtime < po.stat().st_mtime:
            subprocess.run(["msgfmt", "--check", "-o", str(mo), str(po)], check=True)


@pytest.fixture(autouse=True)
def _isolated_media_paths(settings, tmp_path):
    """Redirect filesystem-touching settings to a per-test tmp directory.

    `settings.py` points by default at real network mounts (`/mnt/video/...`,
    `/mnt/jugger/...`) and the dev `medias/` dir. No test should ever read or
    write those; this fixture is autouse so every test gets isolated paths.
    """
    media_root = tmp_path / "medias"
    media_root.mkdir(parents=True, exist_ok=True)
    settings.MEDIA_ROOT = str(media_root)
    settings.TOURNAMENTS_BASE_DIR = tmp_path / "video_source"
    settings.UPLOAD_STAGING_DIR = tmp_path / "upload_staging"
    settings.AUTOEDIT_CACHE = str(tmp_path / "autoedit_cache")
    # The developer's `.envrc` sets a memory cap: the tests start the
    # processes without it, unless one sets it itself.
    settings.JOB_MEMORY_MAX = ""


@pytest.fixture()
def admin_user(db):
    """A superuser: the API needs a signed-in user."""
    from django.contrib.auth import get_user_model

    return get_user_model().objects.create_superuser("admin", password="pw")


@pytest.fixture()
def api_client(admin_user):
    """A DRF APIClient signed in as a superuser, for the real router endpoints."""
    from rest_framework.test import APIClient

    client = APIClient()
    client.force_authenticate(admin_user)
    return client


@pytest.fixture()
def anonymous_client():
    """A DRF APIClient nobody is signed in on."""
    from rest_framework.test import APIClient

    return APIClient()


@pytest.fixture()
def team1(db):
    """A first team fixture."""
    return baker.make("core.Team", name="Alpha", short_name="ALP")


@pytest.fixture()
def team2(db):
    """A second team fixture."""
    return baker.make("core.Team", name="Beta", short_name="BET")


@pytest.fixture()
def tournament(db, settings, tmp_path):
    """A Tournament whose media_path resolves inside tmp_path.

    The autouse fixture above points `settings.TOURNAMENTS_BASE_DIR` at
    `tmp_path / "video_source"`, where the folder of this tournament is made.
    """
    tournament_dir = "test-tournament"
    (settings.TOURNAMENTS_BASE_DIR / tournament_dir / "rushs").mkdir(
        parents=True, exist_ok=True
    )
    return baker.make("core.Tournament", tournament_dir=tournament_dir)


@pytest.fixture()
def game(db, tournament, team1, team2):
    """A Game fixture with two rush files declared (not necessarily on disk)."""
    return baker.make(
        "core.Game",
        tournament=tournament,
        team1=team1,
        team2=team2,
        files=["GH010001.MP4", "GH020001.MP4"],
        archive_video=None,
    )


@pytest.fixture()
def rush_files_factory():
    """Return a callable that materializes a Game's declared rush files on disk."""

    def _make(game_obj, *, content: bytes = b"fake-video-bytes") -> list[Path]:
        rushs_dir = Path(game_obj.tournament.media_path) / "rushs"
        rushs_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for name in game_obj.files:
            path = rushs_dir / name
            path.write_bytes(content)
            paths.append(path)
        return paths

    return _make


@pytest.fixture()
def archived_game(game, tmp_path):
    """A game whose archive exists on disk, as the auto-edit pipeline requires."""
    archive_path = tmp_path / "archive.mp4"
    archive_path.write_bytes(b"fake")
    video = baker.make("core.Video", name="archive")
    baker.make(
        "core.VideoFile",
        video=video,
        quality="archive",
        format="mp4",
        path=str(archive_path),
        fps=59.94,
    )
    game.archive_video = video
    game.save(update_fields=["archive_video"])
    return game


@pytest.fixture()
def render_factory(tmp_path):
    """Return a callable that renders a cut of a game in the given qualities.

    Each file is written to disk unless `on_disk` is false; the callable
    returns the cut's rendered Video and the path of each file.
    """

    def _make(game_obj, *qualities: str, on_disk: bool = True):
        cut = baker.make("core.Cut", game=game_obj, type_cut="MAN")
        video = baker.make("core.Video", name=f"cut{cut.pk}")
        cut.rendered_video = video
        cut.save(update_fields=["rendered_video"])
        paths = {}
        for quality in qualities:
            path = tmp_path / f"cut{cut.pk}_{quality}.mp4"
            if on_disk:
                path.write_bytes(b"mp4")
            baker.make("core.VideoFile", video=video, quality=quality, path=str(path))
            paths[quality] = path
        return video, paths

    return _make
