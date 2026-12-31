"""The API answers in the language the page asks for, English by default."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from django.conf import settings
from django.urls import reverse

LOCALE = Path(settings.BASE_DIR) / "locale"


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (None, "files must be a list."),
        ("en", "files must be a list."),
        ("fr", "files doit être une liste."),
        ("de", "files muss eine Liste sein."),
        ("it", "files must be a list."),
    ],
)
def test_an_error_comes_in_the_asked_language(api_client, game, language, expected):
    headers = {"HTTP_ACCEPT_LANGUAGE": language} if language else {}

    response = api_client.post(
        reverse("game-set-sources", args=[game.pk]),
        {"files": "x"},
        format="json",
        **headers,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == expected


@pytest.mark.parametrize("language", ["fr", "de"])
def test_every_message_is_translated(language):
    """No message of the code is left untranslated, or fuzzy, in a .po file."""
    po = LOCALE / language / "LC_MESSAGES" / "django.po"

    result = subprocess.run(
        ["msgfmt", "--check", "--statistics", "-o", "/dev/null", str(po)],
        capture_output=True,
        text=True,
        env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
        check=True,
    )

    assert "untranslated" not in result.stderr
    assert "fuzzy" not in result.stderr
