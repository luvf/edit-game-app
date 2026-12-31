"""Tests for the YouTube videos page: list, link choices, link and unlink."""

from __future__ import annotations

from datetime import UTC, datetime

from django.urls import reverse
from model_bakery import baker

from core.models.media import VideoMetadata, YTVideo


def _metadata(tournament, name, video_name=""):
    metadata = VideoMetadata(
        name=name, video_name=video_name, tournament=tournament, time_code=0.5
    )
    metadata.save()
    return metadata


class TestOverview:
    def test_lists_the_videos_newest_first_with_their_link(
        self, api_client, tournament
    ):
        metadata = _metadata(tournament, "04110 mh vs lp")
        baker.make(
            YTVideo,
            video_id="old",
            title="Old",
            publication_date=datetime(2025, 1, 1, tzinfo=UTC),
            linked_video=metadata,
        )
        baker.make(
            YTVideo,
            video_id="new",
            title="New",
            publication_date=datetime(2026, 1, 1, tzinfo=UTC),
        )

        rows = api_client.get(reverse("ytvideo-overview")).json()

        assert [row["video_id"] for row in rows] == ["new", "old"]
        assert rows[1]["linked_video"] == metadata.pk
        assert rows[1]["linked_tournament"] == tournament.name
        assert rows[0]["linked_video"] is None

    def test_suggests_the_metadata_named_like_the_title(self, api_client, tournament):
        free = _metadata(tournament, "a", video_name="MH vs LP | DM")
        taken = _metadata(tournament, "b", video_name="Taken")
        baker.make(YTVideo, video_id="t", title="Other", linked_video=taken)
        baker.make(YTVideo, video_id="v1", title="mh vs lp | dm")
        baker.make(YTVideo, video_id="v2", title="Taken")

        rows = {
            row["video_id"]: row
            for row in api_client.get(reverse("ytvideo-overview")).json()
        }

        assert rows["v1"]["suggestion"] == free.pk
        # Already linked to a video: a second one is a duplicate, still offered.
        assert rows["v2"]["suggestion"] == taken.pk


class TestLinkChoices:
    def test_lists_every_metadata_with_its_tournament(self, api_client, tournament):
        metadata = _metadata(tournament, "04110 mh vs lp", video_name="MH vs LP")

        [row] = api_client.get(reverse("ytvideo-link-choices")).json()

        assert row == {
            "pk": metadata.pk,
            "name": "04110 mh vs lp",
            "video_name": "MH vs LP",
            "tournament": tournament.name,
        }


class TestLink:
    def _link(self, api_client, video, metadata_pk):
        return api_client.post(
            reverse("ytvideo-link", args=[video.pk]),
            {"video_metadata": metadata_pk},
            format="json",
        )

    def test_links_and_keeps_the_videos_already_linked(self, api_client, tournament):
        metadata = _metadata(tournament, "g")
        previous = baker.make(YTVideo, video_id="p", linked_video=metadata)
        video = baker.make(YTVideo, video_id="v")

        response = self._link(api_client, video, metadata.pk)

        assert response.status_code == 200
        video.refresh_from_db()
        previous.refresh_from_db()
        assert video.linked_video == metadata
        assert previous.linked_video == metadata

    def test_unlinking_the_chosen_target_forgets_the_choice(
        self, api_client, tournament
    ):
        metadata = _metadata(tournament, "g")
        video = baker.make(YTVideo, video_id="v", linked_video=metadata)
        metadata.yt_target = video
        metadata.save(update_fields=["yt_target"])

        self._link(api_client, video, None)

        metadata.refresh_from_db()
        assert metadata.yt_target is None

    def test_unlinks_with_no_metadata(self, api_client, tournament):
        video = baker.make(
            YTVideo, video_id="v", linked_video=_metadata(tournament, "g")
        )

        self._link(api_client, video, None)

        video.refresh_from_db()
        assert video.linked_video is None

    def test_takes_the_schedule_into_the_metadata(self, api_client, tournament):
        metadata = _metadata(tournament, "g")
        scheduled = datetime(2026, 12, 1, 18, tzinfo=UTC)
        video = baker.make(
            YTVideo, video_id="v", scheduled=True, publication_date=scheduled
        )

        self._link(api_client, video, metadata.pk)

        metadata.refresh_from_db()
        assert metadata.publication_date == scheduled

    def test_refuses_an_unknown_metadata(self, api_client, db):
        video = baker.make(YTVideo, video_id="v")

        assert self._link(api_client, video, 999999).status_code == 400


class TestDuplicates:
    def test_the_overview_counts_the_videos_of_a_metadata(self, api_client, tournament):
        metadata = _metadata(tournament, "g")
        baker.make(
            YTVideo,
            video_id="old",
            linked_video=metadata,
            publication_date=datetime(2025, 1, 1, tzinfo=UTC),
        )
        baker.make(
            YTVideo,
            video_id="new",
            linked_video=metadata,
            publication_date=datetime(2026, 1, 1, tzinfo=UTC),
        )

        rows = {
            row["video_id"]: row
            for row in api_client.get(reverse("ytvideo-overview")).json()
        }

        assert (rows["old"]["shared"], rows["new"]["shared"]) == (2, 2)
        assert (rows["old"]["is_target"], rows["new"]["is_target"]) == (False, True)
        assert rows["new"]["channel_name"] == "JuggerParis"

    def test_choosing_the_target_of_a_metadata(self, api_client, tournament):
        metadata = _metadata(tournament, "g")
        old = baker.make(
            YTVideo,
            video_id="old",
            linked_video=metadata,
            publication_date=datetime(2025, 1, 1, tzinfo=UTC),
        )
        baker.make(
            YTVideo,
            video_id="new",
            linked_video=metadata,
            publication_date=datetime(2026, 1, 1, tzinfo=UTC),
        )

        response = api_client.post(
            reverse("videometadata-set-yt-target", args=[metadata.pk]),
            {"yt_video": old.pk},
            format="json",
        )

        assert response.status_code == 200
        assert response.data["yt_target"] == old.pk
        assert [video["video_id"] for video in response.data["yt_videos"]] == [
            "new",
            "old",
        ]

    def test_refuses_a_target_that_is_not_linked(self, api_client, tournament):
        metadata = _metadata(tournament, "g")
        stranger = baker.make(YTVideo, video_id="s")

        response = api_client.post(
            reverse("videometadata-set-yt-target", args=[metadata.pk]),
            {"yt_video": stranger.pk},
            format="json",
        )

        assert response.status_code == 400


class TestDelete:
    def test_deletes_the_video_here_and_its_target_choice(self, api_client, tournament):
        metadata = _metadata(tournament, "g")
        video = baker.make(YTVideo, video_id="v", linked_video=metadata)
        metadata.yt_target = video
        metadata.save()

        response = api_client.delete(reverse("ytvideo-detail", args=[video.pk]))

        assert response.status_code == 204
        assert not YTVideo.objects.filter(video_id="v").exists()
        metadata.refresh_from_db()
        assert metadata.yt_target is None

    def test_the_overview_names_the_linked_metadata(self, api_client, tournament):
        metadata = _metadata(tournament, "g")
        metadata.video_name = "MH vs LP"
        metadata.save()
        baker.make(YTVideo, video_id="v", linked_video=metadata)

        row = api_client.get(reverse("ytvideo-overview")).json()[0]

        assert row["linked_name"] == "MH vs LP"


class TestQuotaEndpoint:
    def test_tells_the_use_of_the_day_and_the_costs(self, api_client, db):
        response = api_client.get(reverse("ytvideo-quota")).json()

        assert response["used"] == 0
        assert response["limit"] == 10_000
        assert response["costs"]["upload_description"] == 50
