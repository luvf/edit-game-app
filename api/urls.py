"""Urls for API."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from api.views import (
    CardImportViewSet,
    CutViewSet,
    GameViewSet,
    RenderQueueItemViewSet,
    SplitPreviewViewSet,
    TeamViewSet,
    TmpImageViewSet,
    TournamentsViewSet,
    VideoMetadataViewSet,
    VideoViewSet,
    YTVideoViewSet,
)
from api.youtube_oauth import AuthorizeView, CallbackView

# Create your views here.
router = DefaultRouter()
router.register(r"video_metadatas", VideoMetadataViewSet, basename="videometadata")
router.register(r"tmp_images", TmpImageViewSet, basename="tmpimage")
router.register(r"yt_videos", YTVideoViewSet, basename="ytvideo")

router.register(r"tournaments", TournamentsViewSet, basename="tournament")
router.register(r"games", GameViewSet, basename="game")
router.register(r"teams", TeamViewSet, basename="team")
router.register(r"cuts", CutViewSet, basename="cut")
router.register(r"render-queue", RenderQueueItemViewSet, basename="renderqueue")

router.register("videos", VideoViewSet, basename="video")
router.register("cards", CardImportViewSet, basename="card")
router.register("split-previews", SplitPreviewViewSet, basename="split-preview")

urlpatterns = [
    path("youtube/authorize/", AuthorizeView.as_view(), name="youtube-oauth-authorize"),
    path(
        "youtube/oauth/callback/", CallbackView.as_view(), name="youtube-oauth-callback"
    ),
    *router.urls,
]
