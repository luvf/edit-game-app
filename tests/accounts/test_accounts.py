"""Roles, rights, login, and the API asking for them."""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Group
from model_bakery import baker
from rest_framework.test import APIClient

from accounts.rights import RIGHTS, ROLES
from core.models.media import YTChannel


def user_with_role(role: str, django_user_model, name: str = "u"):
    user = django_user_model.objects.create_user(name, password="pw")
    user.groups.add(Group.objects.get(name=role))
    return user


def client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user)
    return client


class TestRoles:
    def test_the_roles_exist_with_their_rights(self, db):
        for name, rights in ROLES.items():
            group = Group.objects.get(name=name)
            held = {
                p.codename
                for p in group.permissions.filter(content_type__app_label="accounts")
            }
            assert held == set(rights)

    def test_every_right_is_a_permission(self, db, django_user_model):
        boss = django_user_model.objects.create_superuser("boss", password="pw")
        assert all(boss.has_perm(f"accounts.{right}") for right in RIGHTS)

    def test_a_user_without_role_holds_no_right(self, db, django_user_model):
        nobody = django_user_model.objects.create_user("nobody", password="pw")
        assert not any(nobody.has_perm(f"accounts.{right}") for right in RIGHTS)


class TestLogin:
    def test_nobody_is_signed_in_at_first(self, db):
        assert APIClient().get("/api/auth/me/").status_code == 403

    def test_login_opens_a_session_and_tells_the_rights(self, db, django_user_model):
        user_with_role("editor", django_user_model, "ed")
        client = APIClient()

        answer = client.post("/api/auth/login/", {"username": "ed", "password": "pw"})

        assert answer.status_code == 200
        assert "create_tournament" in answer.json()["rights"]
        assert "manage_training" not in answer.json()["rights"]
        assert client.get("/api/auth/me/").json()["username"] == "ed"

    def test_wrong_password_is_refused(self, db, django_user_model):
        user_with_role("editor", django_user_model, "ed")
        answer = APIClient().post(
            "/api/auth/login/", {"username": "ed", "password": "nope"}
        )
        assert answer.status_code == 400

    def test_logout_closes_the_session(self, db, django_user_model):
        user_with_role("editor", django_user_model, "ed")
        client = APIClient()
        client.post("/api/auth/login/", {"username": "ed", "password": "pw"})

        assert client.post("/api/auth/logout/").status_code == 204
        assert client.get("/api/auth/me/").status_code == 403

    def test_a_session_change_needs_the_csrf_token(self, db, django_user_model):
        user_with_role("editor", django_user_model, "ed")
        client = APIClient(enforce_csrf_checks=True)
        client.post("/api/auth/login/", {"username": "ed", "password": "pw"})

        assert client.post("/api/tournaments/", {"name": "T"}).status_code == 403


class TestApiNeedsRights:
    def test_a_visitor_sees_the_tournaments_and_nothing_else(
        self, anonymous_client, db
    ):
        tournament = baker.make("core.Tournament")

        assert anonymous_client.get("/api/tournaments/").status_code == 200
        assert (
            anonymous_client.get(f"/api/tournaments/{tournament.pk}/").status_code
            == 200
        )
        for url in (
            "/api/tournaments/storage/",
            f"/api/tournaments/{tournament.pk}/games/",
            "/api/games/",
            "/api/yt_videos/overview/",
        ):
            assert anonymous_client.get(url).status_code in (401, 403), url

    def test_a_visitor_changes_nothing(self, anonymous_client, db):
        tournament = baker.make("core.Tournament")

        assert anonymous_client.post("/api/tournaments/", {}).status_code == 403
        assert (
            anonymous_client.delete(f"/api/tournaments/{tournament.pk}/").status_code
            == 403
        )

    def test_a_user_without_role_reads_but_does_not_change(self, db, django_user_model):
        client = client_for(
            django_user_model.objects.create_user("nobody", password="pw")
        )
        game = baker.make("core.Game")

        assert client.get("/api/games/").status_code == 200
        assert client.patch(f"/api/games/{game.pk}/", {"name": "x"}).status_code == 403
        assert client.post("/api/tournaments/", {}).status_code == 403

    def test_an_editor_may_not_delete(self, db, django_user_model):
        client = client_for(user_with_role("editor", django_user_model))
        game = baker.make("core.Game")

        assert client.delete(f"/api/games/{game.pk}/").status_code == 403
        assert client.post(f"/api/games/{game.pk}/delete-rush/").status_code == 403

    def test_an_admin_role_may_delete(self, db, django_user_model):
        client = client_for(user_with_role("admin", django_user_model))
        game = baker.make("core.Game")

        assert client.delete(f"/api/games/{game.pk}/").status_code == 204

    def test_the_right_of_each_action_is_asked(self, db, django_user_model):
        editor = user_with_role("editor", django_user_model)
        editor.groups.clear()
        client = client_for(editor)

        # Signed in, but holding nothing: every change is refused.
        assert client.get("/api/tournaments/").status_code == 200
        assert client.post("/api/tournaments/", {}).status_code == 403
        assert client.post("/api/yt_videos/refresh/", {}).status_code == 403

    @pytest.mark.parametrize(
        "url", ["/api/yt_videos/overview/", "/api/yt_videos/quota/"]
    )
    def test_youtube_reads_need_youtube_read(self, url, db, django_user_model):
        nobody = django_user_model.objects.create_user("nobody", password="pw")
        assert client_for(nobody).get(url).status_code == 403


class TestChannels:
    def test_the_user_sees_only_their_channels(self, db, django_user_model):
        user = user_with_role("editor", django_user_model)
        mine = YTChannel.objects.create(name="Mine")
        YTChannel.objects.create(name="Other")
        mine.users.add(user)

        names = {
            c["name"] for c in client_for(user).get("/api/yt_videos/channels/").json()
        }

        assert names == {"Mine"}

    def test_refresh_of_a_channel_not_given_is_refused(self, db, django_user_model):
        user = user_with_role("editor", django_user_model)
        other = YTChannel.objects.create(name="Other")

        answer = client_for(user).post("/api/yt_videos/refresh/", {"channel": other.pk})

        assert answer.status_code == 403

    def test_the_quota_tells_each_key(self, db, django_user_model):
        boss = django_user_model.objects.create_superuser("boss", password="pw")
        data = client_for(boss).get("/api/yt_videos/quota/").json()

        assert data["limit"] == 10_000
        assert [k["name"] for k in data["keys"]] == ["default"]


class TestAdminPages:
    def test_the_user_page_shows_roles_and_channels_not_permissions(
        self, client, db, django_user_model
    ):
        boss = django_user_model.objects.create_superuser("boss", password="pw")
        user = user_with_role("editor", django_user_model, "ed")
        client.force_login(boss)

        page = client.get(f"/admin/auth/user/{user.pk}/change/")

        assert page.status_code == 200
        html = page.content.decode()
        assert 'name="groups"' in html
        assert 'name="youtube_channels"' in html
        assert 'name="user_permissions"' not in html

    def test_a_channel_is_given_from_the_user_page(self, client, db, django_user_model):
        boss = django_user_model.objects.create_superuser("boss", password="pw")
        user = user_with_role("editor", django_user_model, "ed")
        channel = YTChannel.objects.create(name="Club")
        client.force_login(boss)

        answer = client.post(
            f"/admin/auth/user/{user.pk}/change/",
            {
                "username": "ed",
                "is_active": "on",
                "groups": [Group.objects.get(name="editor").pk],
                "youtube_channels": [channel.pk],
            },
        )

        assert answer.status_code == 302
        assert list(user.youtube_channels.all()) == [channel]

    def test_a_role_lists_only_the_rights_of_the_app(
        self, client, db, django_user_model
    ):
        boss = django_user_model.objects.create_superuser("boss", password="pw")
        group = Group.objects.get(name="editor")
        client.force_login(boss)

        html = client.get(f"/admin/auth/group/{group.pk}/change/").content.decode()

        assert "Delete tournaments, games and their files" in html
        assert "Can add team" not in html
