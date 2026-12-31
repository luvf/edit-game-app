"""How the API answers the errors the views do not catch."""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler

from core.youtube_interaction.yt_interaction import YouTubeSignInError


def api_exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    """Tell a YouTube token that could not be renewed, instead of a 500."""
    if isinstance(exc, YouTubeSignInError):
        return Response(
            {
                "detail": gettext(
                    "The YouTube sign-in ended and signing in again failed. "
                    "Sign in with the channel on the server, then try again."
                ),
                "code": "youtube_sign_in",
            },
            status=status.HTTP_409_CONFLICT,
        )
    return exception_handler(exc, context)
