"""Tests for core.utils.autoedit: the rows the auto-edit pipeline is told about.

The decisions themselves (which cut, which file) are tested without a database
in `tests/game_autoedit/test_catalog.py`. What is tested here is that the rows
come out faithfully, and that the export and the record read back as the
pipeline expects.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from model_bakery import baker

from core.models.cut import Cut
from core.utils.autoedit import export_catalog, game_entry, proposal_record
from game_autoedit.config import RUSH_QUALITY
from game_autoedit.data.catalog import UnusableGameError
from game_autoedit.data.manifest import load_manifest


def _cut_with_points(game, type_cut: str, points: int = 2) -> Cut:
    """Create a cut carrying real points, so the catalog accepts it."""
    cut = Cut.objects.create(game=game, name=type_cut, type_cut=type_cut)
    cut.set_json(
        {
            "points": [
                {"in": 100 * i, "out": 100 * i + 50} for i in range(1, points + 1)
            ],
            "overlays": [],
        }
    )
    return cut


class TestGameEntry:
    def test_describes_the_game_and_its_group(self, archived_game):
        entry = game_entry(archived_game)

        assert entry.game_id == archived_game.pk
        assert entry.group == archived_game.tournament.name

    def test_reads_the_cut_points_as_filed(self, archived_game):
        cut = _cut_with_points(archived_game, "MAN")

        [entry] = game_entry(archived_game).cuts

        assert entry.cut_id == cut.pk
        assert entry.cut_type == "MAN"
        assert entry.points == ({"in": 100, "out": 150}, {"in": 200, "out": 250})

    def test_a_cut_whose_file_is_gone_has_no_points(self, archived_game):
        cut = _cut_with_points(archived_game, "MAN")
        Path(cut.json_file.path).unlink()

        assert game_entry(archived_game).cuts[0].points is None

    def test_an_unreadable_cut_file_is_empty(self, archived_game):
        cut = Cut.objects.create(game=archived_game, name="x", type_cut="MAN")
        cut.json_file.save("broken.json", ContentFile(b"{not json"), save=True)

        assert game_entry(archived_game).cuts[0].points == ()

    def test_lists_the_archive_renditions(self, archived_game):
        archive = game_entry(archived_game).archive

        assert archive is not None
        assert archive["archive"].fps == pytest.approx(59.94)
        assert archive["archive"].on_disk

    def test_no_attached_video_is_not_an_empty_one(self, game):
        entry = game_entry(game)

        assert entry.archive is None
        assert entry.proxy is None

    def test_lists_the_declared_rushes_in_order(self, game):
        rushes = game_entry(game).rushes

        assert [path.name for path in rushes] == game.files


class TestExport:
    def test_writes_what_the_pipeline_reads(self, archived_game, tmp_path):
        _cut_with_points(archived_game, "MAN")
        path = tmp_path / "manifest.json"

        export_catalog(path)

        [game] = load_manifest(path).catalog.games
        assert game.game_id == archived_game.pk
        assert game.fps == pytest.approx(59.94)
        assert game.points[0].start == pytest.approx(100 / 59.94)

    def test_keeps_the_rejected_games_and_why(self, archived_game, tmp_path):
        _cut_with_points(archived_game, "ML")
        path = tmp_path / "manifest.json"

        export_catalog(path)

        catalog = load_manifest(path).catalog
        assert catalog.games == []
        assert [r.reason for r in catalog.rejected] == ["no human cut"]

    def test_a_game_without_any_cut_is_not_listed(self, archived_game, tmp_path):
        path = tmp_path / "manifest.json"

        catalog = export_catalog(path)

        assert catalog.games == []
        assert catalog.rejected == []

    def test_the_command_writes_into_the_cache(self, archived_game, settings, tmp_path):
        settings.AUTOEDIT_CACHE = str(tmp_path / "cache")
        _cut_with_points(archived_game, "MAN")

        call_command("autoedit_export")

        manifest = json.loads((tmp_path / "cache" / "manifest.json").read_text())
        assert [game["game_id"] for game in manifest["games"]] == [archived_game.pk]


class TestProposalRecord:
    def test_resolves_the_archive(self, archived_game):
        cut = _cut_with_points(archived_game, "ML", points=0)

        record = proposal_record(archived_game, cut_id=cut.pk)

        assert record.cut_id == cut.pk
        assert record.quality == "archive"
        assert record.audio_source.exists()

    def test_falls_back_to_the_rushes(self, game, rush_files_factory):
        rushes = rush_files_factory(game)

        record = proposal_record(game)

        assert record.audio_sources == tuple(rushes)
        assert record.quality == RUSH_QUALITY

    def test_an_incomplete_rush_set_is_refused(self, game, rush_files_factory):
        rush_files_factory(game)
        game.rush_files()[0].unlink()

        with pytest.raises(UnusableGameError, match="rush"):
            proposal_record(game)

    def test_a_game_with_nothing_to_read_says_what_to_do(self, game):
        with pytest.raises(UnusableGameError, match="archive"):
            proposal_record(game)


class TestRushFiles:
    def test_are_listed_whether_or_not_they_exist(self, game):
        assert [path.name for path in game.rush_files()] == game.files

    def test_live_in_the_tournament_rush_directory(self, game):
        expected = Path(game.tournament.media_path) / "rushs"

        assert all(path.parent == expected for path in game.rush_files())

    def test_an_archive_does_not_hide_them(self, game, tmp_path):
        # `get_source_files(force_rush=True)` hands back the archive when a
        # rush is missing; the pipeline must see the rushes themselves.
        video = baker.make("core.Video", name="archive")
        archive = tmp_path / "a.mp4"
        archive.write_bytes(b"fake")
        baker.make(
            "core.VideoFile",
            video=video,
            quality="archive",
            format="mp4",
            path=str(archive),
        )
        game.archive_video = video
        game.save(update_fields=["archive_video"])

        assert archive not in game_entry(game).rushes
