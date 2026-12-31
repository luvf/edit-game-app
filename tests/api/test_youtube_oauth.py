"""Signing a YouTube channel in from the browser."""

from __future__ import annotations

import pickle
from pathlib import Path
from typing import ClassVar

import pytest
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from core.models.media import YTChannel
from core.youtube_interaction import oauth

AUTHORIZE = "/api/youtube/authorize/"
CALLBACK = "/api/youtube/oauth/callback/"


class FakeCredentials:
    token = "access"


class FakeFlow:
    """Google's web flow, without Google."""

    created: ClassVar[list[dict]] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.code_verifier = None
        self.credentials = FakeCredentials()
        self.fetched = None

    @classmethod
    def from_client_secrets_file(cls, path, **kwargs):
        flow = cls(path=path, **kwargs)
        cls.created.append(flow.kwargs)
        return flow

    def authorization_url(self, **kwargs):
        self.code_verifier = "verifier"
        return f"https://accounts.google.test/auth?{kwargs['prompt']}", "state-1"

    def fetch_token(self, code):
        if code == "bad":
            raise ValueError("invalid_grant")
        self.fetched = code


@pytest.fixture(autouse=True)
def _fake_google(monkeypatch, tmp_path):
    secret = tmp_path / "client_secret.json"
    secret.write_text("{}")
    monkeypatch.setattr(oauth, "Flow", FakeFlow)
    monkeypatch.setattr(oauth.YTInteraction, "CLIENT_SECRET_FILE", secret)
    FakeFlow.created = []


@pytest.fixture()
def channel(db, tmp_path):
    return YTChannel.objects.create(
        name="Club", token_file=str(tmp_path / "club.pickle")
    )


@pytest.fixture()
def editor(db, django_user_model, channel):
    user = django_user_model.objects.create_user("ed", password="pw")
    user.groups.add(Group.objects.get(name="editor"))
    channel.users.add(user)
    return user


@pytest.fixture()
def client(editor):
    client = APIClient()
    client.force_login(editor)
    return client


class TestAuthorize:
    def test_gives_the_address_google_signs_the_owner_in_at(self, client, channel):
        answer = client.get(AUTHORIZE, {"channel": channel.pk, "next": "/youtube"})

        assert answer.status_code == 200
        assert answer.json()["url"].startswith("https://accounts.google.test/")
        # Always asks for a refresh token again.
        assert answer.json()["url"].endswith("consent")
        assert FakeFlow.created[0]["redirect_uri"].endswith(CALLBACK)

    def test_the_redirect_can_be_set(self, client, channel, settings):
        settings.YOUTUBE_OAUTH_REDIRECT_URI = (
            "https://club.example/api/youtube/oauth/callback/"
        )

        client.get(AUTHORIZE, {"channel": channel.pk})

        assert (
            FakeFlow.created[0]["redirect_uri"] == settings.YOUTUBE_OAUTH_REDIRECT_URI
        )

    def test_a_visitor_is_refused(self, channel):
        assert APIClient().get(AUTHORIZE, {"channel": channel.pk}).status_code == 403

    def test_a_user_without_the_right_is_refused(self, channel, django_user_model):
        user = django_user_model.objects.create_user("nobody", password="pw")
        channel.users.add(user)
        client = APIClient()
        client.force_login(user)

        assert client.get(AUTHORIZE, {"channel": channel.pk}).status_code == 403

    def test_a_channel_not_given_is_refused(self, client):
        other = YTChannel.objects.create(name="Other")

        assert client.get(AUTHORIZE, {"channel": other.pk}).status_code == 403

    def test_no_oauth_client_is_told(self, client, channel, monkeypatch):
        monkeypatch.setattr(oauth.YTInteraction, "CLIENT_SECRET_FILE", Path())

        answer = client.get(AUTHORIZE, {"channel": channel.pk})

        assert answer.status_code == 409


class TestCallback:
    def start(self, client, channel, next_page="/youtube"):
        client.get(AUTHORIZE, {"channel": channel.pk, "next": next_page})

    def test_keeps_the_token_of_the_channel(self, client, channel):
        self.start(client, channel)

        answer = client.get(CALLBACK, {"state": "state-1", "code": "good"})

        assert answer.status_code == 302
        assert answer["Location"] == "/youtube?youtube=connected"
        with Path(channel.token_file).open("rb") as token:
            assert isinstance(pickle.load(token), FakeCredentials)

    def test_sends_the_verifier_of_the_start_back(self, client, channel):
        self.start(client, channel)
        FakeFlow.created.clear()

        client.get(CALLBACK, {"state": "state-1", "code": "good"})

        assert FakeFlow.created[0]["state"] == "state-1"

    def test_a_wrong_state_keeps_nothing(self, client, channel):
        self.start(client, channel)

        answer = client.get(CALLBACK, {"state": "other", "code": "good"})

        assert answer["Location"] == "/youtube?youtube=failed"
        assert not Path(channel.token_file).exists()

    def test_a_return_nobody_began_keeps_nothing(self, client, channel):
        answer = client.get(CALLBACK, {"state": "state-1", "code": "good"})

        assert answer["Location"].endswith("youtube=failed")
        assert not Path(channel.token_file).exists()

    def test_a_state_works_once(self, client, channel):
        self.start(client, channel)
        client.get(CALLBACK, {"state": "state-1", "code": "good"})

        again = client.get(CALLBACK, {"state": "state-1", "code": "good"})

        assert again["Location"].endswith("youtube=failed")

    def test_google_refusing_the_code_is_told(self, client, channel):
        self.start(client, channel)

        answer = client.get(CALLBACK, {"state": "state-1", "code": "bad"})

        assert answer["Location"] == "/youtube?youtube=failed"
        assert not Path(channel.token_file).exists()

    def test_the_user_denying_access_is_told(self, client, channel):
        self.start(client, channel)

        answer = client.get(CALLBACK, {"state": "state-1", "error": "access_denied"})

        assert answer["Location"] == "/youtube?youtube=failed"

    @pytest.mark.parametrize(
        "evil", ["https://evil.example/", "//evil.example", "/\\evil"]
    )
    def test_the_return_stays_in_the_app(self, client, channel, evil):
        self.start(client, channel, next_page=evil)

        answer = client.get(CALLBACK, {"state": "state-1", "code": "good"})

        assert answer["Location"] == "/youtube?youtube=connected"

    def test_the_page_asked_is_kept(self, client, channel):
        self.start(client, channel, next_page="/games?a=1")

        answer = client.get(CALLBACK, {"state": "state-1", "code": "good"})

        assert answer["Location"] == "/games?a=1&youtube=connected"


class TestLocalSignIn:
    def test_a_server_nobody_sits_at_asks_the_front(self, tmp_path, monkeypatch):
        from google.auth.exceptions import RefreshError

        from core.youtube_interaction.yt_interaction import (
            YouTubeSignInError,
            YTInteraction,
        )

        monkeypatch.setattr(YTInteraction, "_create_service", lambda self: object())
        monkeypatch.setattr(YTInteraction, "CLIENT_SECRET_FILE", "secret.json")
        monkeypatch.setattr(YTInteraction, "LOCAL_SIGN_IN", False)
        interaction = YTInteraction(token_file=tmp_path / "t.pickle", channel_id="UC")

        class Old:
            expired = True
            refresh_token = "r"

            def refresh(self, request):
                raise RefreshError("invalid_grant")

        with pytest.raises(YouTubeSignInError):
            interaction._renew(Old())
