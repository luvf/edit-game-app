"""The index of the admin groups the tables by theme."""

from __future__ import annotations

import pytest
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import translation


@pytest.fixture(autouse=True)
def _restore_language():
    """The locale middleware leaves the language of a request active."""
    yield
    translation.activate(settings.LANGUAGE_CODE)


@pytest.fixture()
def staff_client(client, db):
    user = get_user_model().objects.create_superuser("root", "r@example.com", "pw")
    client.force_login(user)
    return client


def _sections(client):
    response = client.get(reverse("admin:index"))
    return {s["app_label"]: s for s in response.context["app_list"]}


def test_tournament_comes_first(staff_client):
    sections = _sections(staff_client)

    first = next(iter(sections.values()))
    assert first["app_label"] == "tournaments"
    assert [m["object_name"] for m in first["models"]][:3] == [
        "Tournament",
        "Game",
        "Cut",
    ]


def test_no_registered_table_is_hidden(staff_client):
    sections = _sections(staff_client)

    shown = {m["object_name"] for s in sections.values() for m in s["models"]}
    registered = {m.__name__ for m in admin.site._registry}
    assert shown == registered


def test_the_page_of_one_app_is_untouched(staff_client):
    response = staff_client.get(reverse("admin:app_list", args=["core"]))

    assert response.status_code == 200


def test_section_names_are_translated(staff_client):
    response = staff_client.get(
        reverse("admin:index"), headers={"Accept-Language": "fr"}
    )

    assert "Tournois et matchs" in response.content.decode()
