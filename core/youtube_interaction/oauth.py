"""Signing in to YouTube from the browser: Google's web flow.

The channel's owner signs in on their own machine: Google sends them back to
the server with a code, which becomes the channel's token. The "installed
app" flow of `YTInteraction` opens a browser on the server instead.
"""

from __future__ import annotations

import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from google_auth_oauthlib.flow import Flow  # type: ignore[import-untyped]

from core.youtube_interaction.yt_interaction import YTInteraction

if TYPE_CHECKING:
    from core.models.media import YTChannel


class OAuthError(Exception):
    """Google's web flow could not be started or finished."""


@dataclass(frozen=True)
class Authorization:
    """What the server keeps between the start and the return of Google."""

    url: str
    state: str
    code_verifier: str | None


def client_secret_file(channel: YTChannel) -> Path:
    """Return the OAuth client file of the channel's key."""
    key = channel.key()
    path = Path(key.client_secret_file) if key.client_secret_file else None
    path = path or YTInteraction.CLIENT_SECRET_FILE
    if str(path) in ("", "."):
        raise OAuthError("No OAuth client is set: see CLIENT_SECRET_FILE.")
    return path


def _flow(channel: YTChannel, redirect_uri: str, state: str | None = None) -> Flow:
    try:
        return Flow.from_client_secrets_file(
            str(client_secret_file(channel)),
            scopes=YTInteraction.SCOPES,
            redirect_uri=redirect_uri,
            state=state,
        )
    except (OSError, ValueError) as exc:
        raise OAuthError(f"The OAuth client cannot be read: {exc}") from exc


def start(channel: YTChannel, redirect_uri: str) -> Authorization:
    """Return the address Google signs the owner in at."""
    flow = _flow(channel, redirect_uri)
    # `consent` makes Google give a refresh token again, whatever was granted.
    url, state = flow.authorization_url(access_type="offline", prompt="consent")
    return Authorization(url, state, getattr(flow, "code_verifier", None))


def token_path(channel: YTChannel) -> Path:
    """Return where the channel's token lives."""
    return (
        Path(channel.token_file)
        if channel.token_file
        else YTInteraction.DEFAULT_TOKEN_FILE
    )


def finish(
    channel: YTChannel,
    redirect_uri: str,
    authorization: Authorization,
    code: str,
) -> Path:
    """Trade Google's code for the channel's token, and keep it."""
    flow = _flow(channel, redirect_uri, state=authorization.state)
    flow.code_verifier = authorization.code_verifier
    try:
        flow.fetch_token(code=code)
    except Exception as exc:
        raise OAuthError(f"Google refused the code: {exc}") from exc
    path = token_path(channel)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as token:
        pickle.dump(flow.credentials, token)
    return path
