"""Youtube interaction."""

from __future__ import annotations

import logging
import os
import pickle
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, cast

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore[import-untyped]
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Callable

    from googleapiclient.discovery import Resource

    from core.models.media import YTVideo


def parse_youtube_date(value: str) -> datetime:
    """Read a YouTube date, `2026-10-03T16:00:00Z` or with milliseconds, in UTC."""
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def apply_status(video: YtVideoMetadata, status: dict[str, Any]) -> None:
    """Take the privacy and the scheduled date from a video's `status` part."""
    video.status = status.get("privacyStatus", video.status)
    if "publishAt" in status:
        video.date = parse_youtube_date(status["publishAt"])
        video.scheduled = True
    else:
        video.scheduled = False


_DURATION = re.compile(
    r"^P(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?)?$"
)


def parse_duration(value: str) -> int | None:
    """Read a YouTube duration, `PT1H2M3S`, in seconds; None if unreadable."""
    match = _DURATION.match(value or "")
    if match is None:
        return None
    parts = {key: int(number or 0) for key, number in match.groupdict().items()}
    return ((parts["d"] * 24 + parts["h"]) * 60 + parts["m"]) * 60 + parts["s"]


def apply_details(video: YtVideoMetadata, item: dict[str, Any]) -> None:
    """Take the status, the duration and the shape from a `videos.list` item.

    The shape comes from the player: asked with a `maxWidth`, YouTube sizes
    the embed to the video, so a vertical video (a short) is taller than wide.
    """
    if "status" in item:
        apply_status(video, item["status"])
    if "contentDetails" in item:
        video.duration = parse_duration(item["contentDetails"].get("duration", ""))
    player = item.get("player", {})
    if player.get("embedWidth") and player.get("embedHeight"):
        video.vertical = int(player["embedHeight"]) > int(player["embedWidth"])


class YtVideoMetadata:
    """Youtube video metadata."""

    def __init__(  # noqa: PLR0913
        self,
        video_id: str,
        title: str,
        description: str,
        date: datetime,
        status: str,
        *,
        scheduled: bool = False,
        duration: int | None = None,
        vertical: bool | None = None,
    ):
        """Youtube video metadata.

        `date` is the scheduled publication (`publishAt`) when `scheduled`,
        the upload date otherwise.
        """
        self.video_id = video_id
        self.title = title
        self.description = description
        self.date = date
        self.status = status
        self.scheduled = scheduled
        #: Seconds, and whether the picture is taller than wide: what makes a short.
        self.duration = duration
        self.vertical = vertical

    def to_json(self) -> dict[str, Any]:
        """Get the body of the update request."""
        return {
            "id": self.video_id,
            "snippet": {
                "title": self.title,
                "description": self.description,
                "tags": ["jugger", "tournament", "sport"],
                "categoryId": "17",
                "kids": False,  # Specifies if the Video if for kids or not. Defaults to False.
            },
            "status": self._set_status(),
        }

    def _set_status(self) -> dict[str, str | bool]:
        """Site the status of the video."""
        if self.status in ("private", "unlisted"):
            if self.date > datetime.now(self.date.tzinfo):
                return {
                    "privacyStatus": "private",
                    "publishAt": self.date.isoformat(),
                    "embeddable": True,
                }

        return {}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> YtVideoMetadata:
        """Create a YtVideoMetadata object from a json returned by the API."""
        scheduled = "publishAt" in data["status"]
        base_date = (
            data["status"]["publishAt"] if scheduled else data["snippet"]["publishedAt"]
        )
        fixed_date = parse_youtube_date(base_date)
        if data["kind"] == "youtube#video":
            video_id = data["id"]
        else:
            video_id = data["snippet"]["resourceId"]["videoId"]
        return YtVideoMetadata(
            video_id=video_id,
            title=data["snippet"]["title"],
            description=data["snippet"]["description"],
            date=fixed_date,
            status=data["status"]["privacyStatus"],
            scheduled=scheduled,
        )

    @classmethod
    def from_ytvideo_model(cls, yt_video: YTVideo) -> YtVideoMetadata:
        """Create a YtVideoMetadata object from a YTVideo model."""
        if yt_video.linked_video is None:
            raise ValueError("YTVideo has no linked video")
        return YtVideoMetadata(
            video_id=yt_video.video_id,
            title=yt_video.linked_video.video_name,
            description=yt_video.linked_video.description,
            status=yt_video.privacy_status,
            date=yt_video.linked_video.publication_date,
        )


#: The longest title YouTube accepts.
YOUTUBE_TITLE_MAX = 100


def fit_title(title: str) -> str:
    """Cut a title to the length YouTube accepts."""
    return title[:YOUTUBE_TITLE_MAX].rstrip()


class YouTubeSignInError(Exception):
    """The channel's token is no longer good and signing in again failed.

    Google ends a token after 7 days while the project is in "testing", or
    when the access is revoked. The answer to the user: sign in again.
    """


class YTInteraction:
    """Youtube interaction. main class."""

    #: Whether a token Google refuses opens a browser on this machine to sign in
    #: again. Off on a server nobody sits at: the user signs in from the front.
    LOCAL_SIGN_IN = os.getenv("YOUTUBE_LOCAL_SIGN_IN", "1") == "1"

    #: How long a sign in again waits for the browser's answer, in seconds.
    SIGN_IN_TIMEOUT = int(os.getenv("YOUTUBE_SIGN_IN_TIMEOUT", "300"))

    API_NAME = "youtube"
    API_VERSION = "v3"
    """SCOPES = ['https://www.googleapis.com/auth/youtube.force-ssl',
              'https://www.googleapis.com/auth/youtube.upload',
              'https://www.googleapis.com/auth/youtube']"""
    SCOPES: ClassVar[list[str]] = ["https://www.googleapis.com/auth/youtube"]

    CLIENT_SECRET_FILE = Path(os.getenv("CLIENT_SECRET_FILE", ""))
    CHANNEL_ID = str(os.getenv("CHANNEL_ID", ""))  # may not be needed
    # This OAuth 2.0 access scope allows for read-only access to the authenticated
    # user's account, but not other types of account access.

    #: The OAuth token used when no channel gives its own.
    DEFAULT_TOKEN_FILE = Path(
        os.getenv("YOUTUBE_TOKEN_FILE", f"token_{API_NAME}_{API_VERSION}.pickle")
    )

    #: Quota units each kind of call costs (YouTube Data API v3).
    COSTS: ClassVar[dict[str, int]] = {
        "channels.list": 1,
        "playlistItems.list": 1,
        "videos.list": 1,
        "videos.update": 50,
        # An upload spends the project's upload allowance (100 a day), not
        # the 10 000 units: see `UPLOAD_METHOD`.
        "videos.insert": 1,
        "thumbnails.set": 50,
    }

    def __init__(
        self,
        *,
        token_file: Path | None = None,
        channel_id: str | None = None,
        client_secret_file: Path | None = None,
        on_call: Callable[[str, int], None] | None = None,
    ) -> None:
        """Connect to YouTube as the channel whose OAuth token is `token_file`.

        The token decides the channel: `channels().list(mine=True)` answers
        with the channel that granted it. `on_call` hears every call made,
        with its quota cost: the daily quota is shared by everything that
        uses this Google project.
        """
        self.token_file = token_file or self.DEFAULT_TOKEN_FILE
        #: The OAuth client of the Google project the quota is spent on.
        self.client_secret_file = client_secret_file or self.CLIENT_SECRET_FILE
        self.channel_id = channel_id or self.CHANNEL_ID
        self.on_call = on_call
        self.service = self._create_service()
        if str(self.client_secret_file) == "":
            raise ValueError("CLIENT_SECRET_FILE is not set you can set it in .direnv")
        if str(self.channel_id) == "":
            raise ValueError("CHANNEL_ID is not set you can set it in .direnv")

    def get_all_videos(
        self, from_date: datetime = datetime(2023, 12, 10, tzinfo=UTC)
    ) -> list[YtVideoMetadata]:
        """Get all videos uploaded to the channel."""
        uploads_playlist = self._get_my_uploads_list()
        if uploads_playlist is None:
            return []
        videos = self._get_video_list(uploads_playlist, from_date)
        self._read_details(videos)
        return videos

    #: The player is sized to the video only when a maximum size is asked.
    PLAYER_MAX_WIDTH = 320

    def _read_details(self, videos: list[YtVideoMetadata]) -> None:
        """Give each video its schedule, its duration and its shape.

        The uploads playlist only tells the privacy: the scheduled date
        (`publishAt`), the duration and the player size are on the video
        itself, read here 50 at a time. More parts cost no more quota.
        """
        by_id = {video.video_id: video for video in videos}
        ids = list(by_id)
        for start in range(0, len(ids), 50):
            response = self._execute(
                self.service.videos().list(  # type: ignore[attr-defined]
                    part="status,contentDetails,player",
                    id=",".join(ids[start : start + 50]),
                    maxWidth=self.PLAYER_MAX_WIDTH,
                ),
                "videos.list",
            )
            for item in response.get("items", []):
                apply_details(by_id[item["id"]], item)

    def read_videos(self, video_ids: list[str]) -> list[YtVideoMetadata]:
        """Read these videos by id, 50 a call (1 unit each).

        A video YouTube no longer has, deleted or not visible to this
        account, is simply not in the answer.
        """
        output: list[YtVideoMetadata] = []
        for start in range(0, len(video_ids), 50):
            response = self._execute(
                self.service.videos().list(  # type: ignore[attr-defined]
                    part="snippet,status,contentDetails,player",
                    id=",".join(video_ids[start : start + 50]),
                    maxWidth=self.PLAYER_MAX_WIDTH,
                ),
                "videos.list",
            )
            for item in response.get("items", []):
                video = YtVideoMetadata.from_json(item)
                apply_details(video, item)
                output.append(video)
        return output

    def _renew(self, cred: Any) -> Any:
        """Return good credentials: refresh the token, or sign in again.

        A refresh Google refuses (the token ended, or was revoked) is noticed
        here: the old token is dropped and the channel's owner signs in again
        in a browser opened by this machine, once. Where nobody answers
        within `SIGN_IN_TIMEOUT`, `YouTubeSignInError` says so.
        """
        if cred and cred.expired and cred.refresh_token:
            try:
                cred.refresh(Request())
            except RefreshError:
                logger.warning(
                    "The YouTube token %s ended: signing in again.", self.token_file
                )
            else:
                return cred
        if not self.LOCAL_SIGN_IN:
            raise YouTubeSignInError(
                f"The token {self.token_file} is no longer good: sign the channel in again."
            )
        flow = InstalledAppFlow.from_client_secrets_file(
            self.client_secret_file, self.SCOPES
        )
        try:
            return flow.run_local_server(timeout_seconds=self.SIGN_IN_TIMEOUT)
        except Exception as exc:
            raise YouTubeSignInError(
                f"Signing in again to YouTube failed ({exc}). "
                f"Sign in with the channel to renew {self.token_file}."
            ) from exc

    def _create_service(self) -> Resource:
        """Create the service, request google credentials."""
        if str(self.client_secret_file) == "":
            raise ValueError("CLIENT_SECRET_FILE is not set you can set it in .direnv")

        cred = None

        pickle_file = self.token_file

        if pickle_file.exists():
            with pickle_file.open("rb") as token:
                cred = pickle.load(token)

        if not cred or not cred.valid:
            cred = self._renew(cred)

            with pickle_file.open("wb") as token:
                pickle.dump(cred, token)

        try:
            service = build(self.API_NAME, self.API_VERSION, credentials=cred)
            print(
                "[google_authentication] [Create_Service] service created successfully - "
                + str(self.API_NAME)
            )
        except Exception as e:
            print("[google_authentication] [Create_Service] Unable to connect.")
            print("[google_authentication] [Create_Service] ERROR : " + str(e))
            raise ValueError("Unable to create service") from e
        else:
            return service

    def _get_my_uploads_list(self) -> dict[str, Any] | None:
        # Retrieve the contentDetails part of the channel resource for the
        # authenticated user's channel.
        request = self.service.channels().list(mine=True, part="contentDetails")  # type: ignore[attr-defined]

        channels_response = self._execute(request, "channels.list")
        for channel in channels_response["items"]:
            # From the API response, extract the playlist ID that identifies the list
            # of videos uploaded to the authenticated user's channel.
            return cast(
                dict[str, Any], channel["contentDetails"]["relatedPlaylists"]["uploads"]
            )

        return None

    def _get_video_list(
        self, uploads_playlist_id: dict[str, Any], from_date: datetime
    ) -> list[YtVideoMetadata]:
        """Get the list of videos uploaded to the channel.

        Args:
            uploads_playlist_id: id of the uploads playlist
            from_date: date from which to start the search
        return:
            list of videos metadata
        """
        _from_date = from_date.replace(tzinfo=UTC)
        output: list[YtVideoMetadata] = []

        playlist_items_list_request = self.service.playlistItems().list(  # type: ignore[attr-defined]
            playlistId=uploads_playlist_id,
            part="snippet,contentDetails,status",
            maxResults=50,
        )

        print("Videos in list %s" % uploads_playlist_id)
        while playlist_items_list_request:
            playlist_items_list_response = self._execute(
                playlist_items_list_request, "playlistItems.list"
            )

            output += [
                YtVideoMetadata.from_json(playlist_item)
                for playlist_item in playlist_items_list_response["items"]
            ]

            playlist_items_list_request = self.service.playlistItems().list_next(  # type: ignore[attr-defined]
                playlist_items_list_request, playlist_items_list_response
            )

        return output

    def get_video(self, video_id: str) -> YtVideoMetadata:
        """Get the video metadata.

        Args:
            video_id: video id
        Returns:
            response of the get request dictionairy with the following keys:
                videoid, title, description, date, status
        """
        item = self._execute(
            self.service.videos().list(  # type: ignore[attr-defined]
                part="snippet,contentDetails,status", id=video_id
            ),
            "videos.list",
        )["items"][0]
        return YtVideoMetadata.from_json(item)

    def update_video(self, body: YtVideoMetadata) -> YtVideoMetadata:
        """Update the video metadata.

        Args:
            video_id: video id
            body: body of the update request (see https://developers.google.com/youtube/v3/docs/videos/update)

        Returns:
            response: response of the update request
        """
        request = self.service.videos().update(  # type: ignore[attr-defined]
            part="snippet,contentDetails,status", body=body.to_json()
        )
        response = self._execute(request, "videos.update")
        return YtVideoMetadata.from_json(response)

    #: The method whose calls count against the daily uploads, not the units.
    UPLOAD_METHOD: ClassVar[str] = "videos.insert"
    #: The parts of an upload, sent one by one, in bytes.
    UPLOAD_CHUNK = 64 * 1024 * 1024

    def upload_video(
        self, path: Path, *, title: str, description: str, privacy: str
    ) -> YtVideoMetadata:
        """Upload a video file to the channel and return what YouTube made of it.

        `privacy` is `private` or `unlisted`: nothing is published by this.
        The file goes in parts; a part that fails is tried again a few times,
        the whole upload is not resumed after that.
        """
        body = {
            "snippet": {"title": title, "description": description},
            "status": {
                "privacyStatus": privacy,
                "selfDeclaredMadeForKids": False,
                "embeddable": True,
            },
        }
        request = self.service.videos().insert(  # type: ignore[attr-defined]
            part="snippet,status",
            body=body,
            media_body=MediaFileUpload(
                str(path),
                mimetype="video/mp4",
                chunksize=self.UPLOAD_CHUNK,
                resumable=True,
            ),
        )
        response = None
        try:
            while response is None:
                _, response = request.next_chunk(num_retries=3)
        finally:
            # A failed upload is counted too: YouTube counts it.
            if self.on_call is not None:
                self.on_call(self.UPLOAD_METHOD, self.COSTS[self.UPLOAD_METHOD])
        return YtVideoMetadata.from_json(response)

    def set_miniature(self, video_id: str, image_file: Path) -> None:
        """Set the thumbnail of the video.

        Args:
            video_id: video id
            image_file: local path to the image file.
        """
        request = self.service.thumbnails().set(  # type: ignore[attr-defined]
            videoId=video_id,
            media_body=MediaFileUpload(image_file),
        )
        self._execute(request, "thumbnails.set")

    def _execute(self, request: Any, method: str) -> Any:
        """Run a request, and report what it cost to `on_call`.

        A failed call is reported too: YouTube counts it against the quota.
        """
        try:
            return request.execute()
        finally:
            if self.on_call is not None:
                self.on_call(method, self.COSTS[method])
