"""Login, logout and who am I, for the front."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth import authenticate, login, logout
from django.utils.decorators import method_decorator
from django.utils.translation import gettext
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.rights import RIGHTS, perm_name

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from rest_framework.request import Request


def user_payload(user: AbstractBaseUser | AnonymousUser) -> dict[str, Any]:
    """Return who the user is and what they may do."""
    return {
        "username": user.get_username(),
        "is_admin": bool(getattr(user, "is_superuser", False)),
        "rights": [right for right in RIGHTS if user.has_perm(perm_name(right))],
    }


@method_decorator(ensure_csrf_cookie, name="dispatch")
class MeView(APIView):
    """GET: the signed-in user and their rights; 403 when nobody is.

    Also sets the CSRF cookie the front sends back on every change.
    """

    permission_classes = (AllowAny,)

    def get(self, request: Request) -> Response:
        """Return the user, or tell nobody is signed in."""
        if not request.user.is_authenticated:
            return Response(
                {"detail": gettext("Not signed in.")},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(user_payload(request.user))


class LoginView(APIView):
    """POST `username` and `password`: opens a session."""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    def post(self, request: Request) -> Response:
        """Sign in, or answer 400 when the credentials are wrong."""
        user = authenticate(
            request,
            username=str(request.data.get("username") or ""),
            password=str(request.data.get("password") or ""),
        )
        if user is None:
            return Response(
                {"detail": gettext("Wrong username or password.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        login(request._request, user)  # noqa: SLF001
        return Response(user_payload(user))


class LogoutView(APIView):
    """POST: closes the session."""

    permission_classes = (AllowAny,)

    def post(self, request: Request) -> Response:
        """Sign out."""
        logout(request._request)  # noqa: SLF001
        return Response(status=status.HTTP_204_NO_CONTENT)
