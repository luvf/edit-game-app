"""Signing in a YouTube channel from the browser.

`authorize` gives the address to send the user to; Google brings them back
to `callback`, which keeps the channel's token and returns to the page.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.translation import gettext
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import ActionRights
from core.models.media import YTChannel
from core.youtube_interaction import oauth

if TYPE_CHECKING:
    from django.http import HttpResponse
    from rest_framework.request import Request

#: The session key holding a sign in under way.
SESSION_KEY = "youtube_oauth"
#: Where the user lands when nothing says otherwise.
DEFAULT_NEXT = "/youtube"


def safe_next(value: str | None) -> str:
    """Return a page of this app: never an address that leaves it."""
    if value and value.startswith("/") and not value.startswith(("//", "/\\")):
        return value
    return DEFAULT_NEXT


def redirect_uri(request: Request) -> str:
    """Return the address Google brings the user back to."""
    from django.conf import settings

    return settings.YOUTUBE_OAUTH_REDIRECT_URI or request.build_absolute_uri(
        reverse("youtube-oauth-callback")
    )


def back_to(page: str, outcome: str) -> HttpResponseRedirect:
    """Send the browser back to the page, saying how it went."""
    sep = "&" if "?" in page else "?"
    return HttpResponseRedirect(f"{page}{sep}youtube={outcome}")


class AuthorizeView(APIView):
    """GET `?channel=<pk>&next=<page>`: the address Google signs the owner in at."""

    permission_classes = (ActionRights,)
    #: There is no action on an APIView: its one verb needs this right.
    rights: ClassVar[dict[str | None, str]] = {None: "youtube_write"}

    def get(self, request: Request) -> Response:
        """Start a sign in, kept in the session until Google answers."""
        channel = (
            YTChannel.objects.usable_by(request.user)
            .filter(pk=request.query_params.get("channel") or 0)
            .first()
        )
        if channel is None:
            return Response(
                {"detail": gettext("You may not act on this YouTube channel.")},
                status=status.HTTP_403_FORBIDDEN,
            )
        uri = redirect_uri(request)
        try:
            authorization = oauth.start(channel, uri)
        except oauth.OAuthError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        request.session[SESSION_KEY] = {
            "channel": channel.pk,
            "state": authorization.state,
            "code_verifier": authorization.code_verifier,
            "redirect_uri": uri,
            "next": safe_next(request.query_params.get("next")),
        }
        return Response({"url": authorization.url})


class CallbackView(APIView):
    """GET `?state=&code=`: Google brings the user back; keeps the token."""

    permission_classes = (ActionRights,)
    rights: ClassVar[dict[str | None, str]] = {None: "youtube_write"}

    def get(self, request: Request) -> HttpResponse:
        """Finish the sign in kept in the session, then go back to the page."""
        pending = request.session.pop(SESSION_KEY, None)
        if not pending:
            return back_to(DEFAULT_NEXT, "failed")
        page = pending["next"]
        params = request.query_params
        # The state is what ties this return to the sign in this session began.
        if params.get("state") != pending["state"] or not params.get("code"):
            return back_to(page, "failed")
        channel = (
            YTChannel.objects.usable_by(request.user)
            .filter(pk=pending["channel"])
            .first()
        )
        if channel is None:
            return back_to(page, "failed")
        try:
            oauth.finish(
                channel,
                pending["redirect_uri"],
                oauth.Authorization("", pending["state"], pending["code_verifier"]),
                str(params["code"]),
            )
        except oauth.OAuthError:
            return back_to(page, "failed")
        return back_to(page, "connected")
