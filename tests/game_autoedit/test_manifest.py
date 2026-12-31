"""Tests for game_autoedit.data.manifest: the catalog the pipeline reads."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from game_autoedit.data.catalog import Catalog, LabeledGame, Rejection
from game_autoedit.data.labels import Segment
from game_autoedit.data.manifest import (
    ManifestError,
    game_from_json,
    game_to_json,
    load_game,
    load_manifest,
    save_game,
    save_manifest,
)

GAME = LabeledGame(
    game_id=478,
    name="A vs B",
    group="XIII TNZ",
    audio_sources=(Path("/a/archive.mkv"),),
    fps=60000 / 1001,
    quality="archive",
    video_sources=(Path("/a/low.mp4"),),
    points=(Segment(12.4, 51.0, "left"), Segment(60.0, 90.5)),
    point_warnings=("point illisible ignoré: {}",),
    cut_id=12,
    cut_type="MAN",
    reviewed=True,
)


class TestGameRecord:
    def test_round_trips(self):
        assert game_from_json(json.loads(json.dumps(game_to_json(GAME)))) == GAME

    def test_points_are_in_seconds_and_say_who_scored(self):
        assert game_to_json(GAME)["points"][0] == {
            "in": 12.4,
            "out": 51.0,
            "point": "left",
        }

    def test_a_game_to_propose_for_carries_no_points(self, tmp_path):
        bare = LabeledGame(
            game_id=1, name="", group="", audio_sources=(Path("/r/1.MP4"),), fps=50.0
        )

        assert load_game(save_game(bare, tmp_path / "game.json")) == bare


class TestManifest:
    def test_round_trips(self, tmp_path):
        catalog = Catalog(
            games=[GAME], rejected=[Rejection(9, "C vs D", "XIII TNZ", "vide")]
        )
        exported_at = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)

        manifest = load_manifest(
            save_manifest(catalog, tmp_path / "m.json", exported_at=exported_at)
        )

        assert manifest.catalog == catalog
        assert manifest.exported_at == exported_at

    def test_leaves_no_partial_file_behind(self, tmp_path):
        directory = tmp_path / "cache"
        save_manifest(Catalog(games=[], rejected=[]), directory / "m.json")

        assert [path.name for path in directory.iterdir()] == ["m.json"]

    def test_a_missing_export_says_how_to_make_one(self, tmp_path):
        with pytest.raises(ManifestError, match="autoedit-export"):
            load_manifest(tmp_path / "absent.json")

    def test_an_unreadable_export_is_reported(self, tmp_path):
        path = tmp_path / "m.json"
        path.write_text("{not json")

        with pytest.raises(ManifestError, match="unreadable"):
            load_manifest(path)

    def test_an_export_of_another_version_is_refused(self, tmp_path):
        path = tmp_path / "m.json"
        path.write_text(json.dumps({"version": 0, "games": [], "rejected": []}))

        with pytest.raises(ManifestError, match="version"):
            load_manifest(path)

    @pytest.mark.parametrize(
        ("elapsed", "expected"),
        [
            (timedelta(minutes=5), "5 min"),
            (timedelta(hours=3), "3 h"),
            (timedelta(days=2), "2 j"),
        ],
    )
    def test_says_how_old_it_is(self, tmp_path, elapsed, expected):
        now = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
        path = save_manifest(
            Catalog(games=[], rejected=[]),
            tmp_path / "m.json",
            exported_at=now - elapsed,
        )

        assert load_manifest(path).age(now) == expected
