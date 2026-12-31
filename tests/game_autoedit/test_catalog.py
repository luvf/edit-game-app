"""Tests for game_autoedit.data.catalog.

Every decision about a game is taken here, from a `GameEntry` the application
filled in: no database is involved. What turns rows into entries is tested in
`tests/core/test_autoedit.py`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from game_autoedit.config import (
    ARCHIVE_QUALITIES,
    AUDIO_QUALITY,
    DEFAULT_FPS,
    RUSH_QUALITY,
)
from game_autoedit.data.catalog import (
    CutEntry,
    FileEntry,
    GameEntry,
    UnusableGameError,
    _audio_source,
    _rush_source,
    build_catalog,
    pick_cut,
    predictable_game,
)


def _file(directory: Path, name: str, *, on_disk: bool = True, fps=None) -> FileEntry:
    """A rendition, written to disk unless told otherwise."""
    path = directory / name
    if on_disk:
        path.write_bytes(b"fake")
    return FileEntry(path=path, fps=fps)


def _cut(cut_type: str, cut_id: int = 1, points: int = 2) -> CutEntry:
    return CutEntry(
        cut_id=cut_id,
        cut_type=cut_type,
        points=tuple(
            {"in": 100 * i, "out": 100 * i + 50} for i in range(1, points + 1)
        ),
    )


def _game(**fields) -> GameEntry:
    return GameEntry(**{"game_id": 1, "name": "g", "group": "T", **fields})


@pytest.fixture()
def archive(tmp_path):
    """The archive slot of a game whose master is on disk."""
    return {"archive": _file(tmp_path, "archive.mp4", fps=59.94)}


@pytest.fixture()
def rushes(tmp_path):
    """Two rushes on disk, in order."""
    paths = (tmp_path / "GH010001.MP4", tmp_path / "GH020001.MP4")
    for path in paths:
        path.write_bytes(b"fake")
    return paths


class TestArchiveQualities:
    def test_archive_is_preferred_over_high(self):
        assert ARCHIVE_QUALITIES.index("archive") < ARCHIVE_QUALITIES.index("high")

    def test_both_historical_names_are_accepted(self):
        assert set(ARCHIVE_QUALITIES) == {"archive", "high"}


class TestFileEntry:
    def test_a_row_without_path_is_not_on_disk(self):
        assert not FileEntry(path=None).on_disk

    def test_a_path_the_filesystem_refuses_is_not_on_disk(self):
        assert not FileEntry(path=Path("/a/\0b")).on_disk


class TestAudioSource:
    def test_finds_the_modern_archive(self, tmp_path):
        game = _game(archive={"archive": _file(tmp_path, "archive.mp4", fps=59.94)})

        source = _audio_source(game, AUDIO_QUALITY)

        assert source.path == tmp_path / "archive.mp4"
        assert source.quality == "archive"
        assert source.fps == pytest.approx(59.94)

    def test_falls_back_to_the_older_high_label(self, tmp_path):
        # Masters rendered before the "archive" quality existed sit under
        # "high"; dropping them cost half the archived tournaments.
        game = _game(archive={"high": _file(tmp_path, "old.mp4")})

        source = _audio_source(game, AUDIO_QUALITY)

        assert source.path == tmp_path / "old.mp4"
        assert source.quality == "high"

    def test_prefers_archive_when_both_are_on_disk(self, tmp_path):
        game = _game(
            archive={
                "archive": _file(tmp_path, "new.mp4"),
                "high": _file(tmp_path, "old.mp4"),
            }
        )

        assert _audio_source(game, AUDIO_QUALITY).path == tmp_path / "new.mp4"

    def test_skips_a_row_whose_file_is_gone(self, tmp_path):
        game = _game(
            archive={
                "archive": _file(tmp_path, "new.mp4", on_disk=False),
                "high": _file(tmp_path, "old.mp4"),
            }
        )

        assert _audio_source(game, AUDIO_QUALITY).path == tmp_path / "old.mp4"

    def test_reports_which_rows_exist_when_none_is_on_disk(self, tmp_path):
        game = _game(archive={"high": _file(tmp_path, "old.mp4", on_disk=False)})

        source = _audio_source(game, AUDIO_QUALITY)

        assert source.path is None
        assert "high" in (source.reason or "")

    def test_reports_a_missing_row(self):
        source = _audio_source(_game(archive={}), AUDIO_QUALITY)

        assert source.path is None
        assert "in the database" in (source.reason or "")

    def test_reports_a_missing_video(self):
        source = _audio_source(_game(), AUDIO_QUALITY)

        assert source.path is None
        assert "attached" in (source.reason or "")

    def test_defaults_the_fps_when_unknown(self, tmp_path):
        game = _game(archive={"archive": _file(tmp_path, "new.mp4", fps=None)})

        assert _audio_source(game, AUDIO_QUALITY).fps == pytest.approx(DEFAULT_FPS)

    def test_a_non_archive_quality_has_no_fallback(self, tmp_path):
        game = _game(proxy={"medium": _file(tmp_path, "proxy.mp4")})

        assert _audio_source(game, "low").path is None


class TestRushSource:
    """The fallback for a game filmed before anything was encoded."""

    def test_reads_the_rushes_in_order(self, rushes):
        source = _rush_source(_game(rushes=rushes))

        assert source.paths == rushes
        assert source.quality == RUSH_QUALITY

    def test_refuses_an_incomplete_set(self, tmp_path):
        # The archive concatenates every rush; one missing file shifts every
        # timestamp after the hole, which is worse than proposing nothing.
        there = tmp_path / "there.MP4"
        there.write_bytes(b"fake")
        game = _game(rushes=(there, tmp_path / "gone.MP4"))

        source = _rush_source(game)

        assert source.path is None
        assert "gone.MP4" in (source.reason or "")

    def test_reports_a_game_with_no_rush_at_all(self):
        source = _rush_source(_game())

        assert source.path is None
        assert "no rush" in (source.reason or "")

    def test_defaults_the_fps_when_the_file_is_not_readable(self, rushes):
        assert _rush_source(_game(rushes=rushes)).fps == pytest.approx(DEFAULT_FPS)

    def test_the_rush_quality_is_served_by_the_fallback(self, rushes):
        assert _audio_source(_game(rushes=rushes), RUSH_QUALITY).paths == rushes


class TestVideoSources:
    def test_pictures_come_from_the_archive_not_a_proxy(self, tmp_path, archive):
        game = _game(
            archive=archive,
            proxy={
                "medium": _file(tmp_path, "medium.mp4"),
                "low": _file(tmp_path, "low.mp4"),
            },
            cuts=(_cut("MAN"),),
        )

        [entry] = build_catalog([game]).games

        assert entry.video_sources == entry.audio_sources == (tmp_path / "archive.mp4",)


class TestPickCut:
    def test_prefers_a_cut_from_a_real_edit(self):
        assert pick_cut([_cut("VID", 1), _cut("OTIO", 2)]).cut_type == "OTIO"

    def test_falls_back_to_the_reconstructed_one(self):
        assert pick_cut([_cut("VID", 1)]).cut_type == "VID"

    def test_ties_go_to_the_most_recent_row(self):
        assert pick_cut([_cut("VID", 1), _cut("VID", 9)]).cut_id == 9


class TestBuildCatalog:
    """What can be trained on: a human cut with points, and an archive."""

    def test_labels_come_out_in_seconds_at_the_archive_rate(self, archive):
        game = _game(
            archive=archive,
            cuts=(CutEntry(1, "MAN", ({"in": 5994, "out": 11988, "point": "left"},)),),
        )

        [entry] = build_catalog([game]).games

        assert entry.points[0].start == pytest.approx(100.0)
        assert entry.points[0].end == pytest.approx(200.0)
        assert entry.points[0].point == "left"
        assert entry.labels().segments == list(entry.points)

    def test_carries_the_group(self, archive):
        game = _game(group="XIII TNZ", archive=archive, cuts=(_cut("MAN"),))

        assert build_catalog([game]).groups() == ["XIII TNZ"]

    def test_a_game_labelled_only_by_the_model_is_rejected(self, archive):
        catalog = build_catalog([_game(archive=archive, cuts=(_cut("ML"),))])

        assert catalog.games == []
        assert [r.reason for r in catalog.rejected] == ["no human cut"]

    def test_a_reviewed_cut_says_so_and_an_older_one_does_not(self, archive):
        reviewed = CutEntry(
            cut_id=1, cut_type="ML", points=_cut("ML").points, reviewed=True
        )
        catalog = build_catalog(
            [
                _game(game_id=1, archive=archive, cuts=(reviewed,)),
                _game(game_id=2, archive=archive, cuts=(_cut("VID"),)),
            ]
        )

        assert [game.reviewed for game in catalog.games] == [True, False]

    def test_a_human_cut_still_wins_when_a_proposal_sits_next_to_it(self, archive):
        game = _game(archive=archive, cuts=(_cut("ML", 1), _cut("MAN", 2)))

        assert [entry.cut_id for entry in build_catalog([game]).games] == [2]

    def test_a_missing_cut_file_is_reported(self, archive):
        game = _game(archive=archive, cuts=(CutEntry(1, "MAN", None),))

        assert build_catalog([game]).rejection_counts() == {"no cut file": 1}

    def test_an_empty_cut_is_reported(self, archive):
        game = _game(archive=archive, cuts=(_cut("MAN", points=0),))

        assert build_catalog([game]).rejection_counts() == {"empty cut file": 1}

    def test_training_material_still_requires_an_archive(self, rushes):
        # The measurements were made on one audio profile; a proposal may fall
        # back, a training set may not.
        catalog = build_catalog([_game(rushes=rushes, cuts=(_cut("MAN"),))])

        assert catalog.games == []
        assert [r.reason for r in catalog.rejected] == ["no archive video attached"]

    def test_select_narrows_games_and_rejections(self, archive):
        catalog = build_catalog(
            [
                _game(game_id=1, group="A", archive=archive, cuts=(_cut("MAN"),)),
                _game(game_id=2, group="B", archive=archive, cuts=(_cut("MAN"),)),
                _game(game_id=3, group="A", cuts=(_cut("ML"),)),
            ]
        )

        selected = catalog.select(groups=["A"])

        assert [game.game_id for game in selected.games] == [1]
        assert [rejection.game_id for rejection in selected.rejected] == [3]
        assert [g.game_id for g in catalog.select(game_ids=[2]).games] == [2]
        left = catalog.select(exclude_groups=["A"])
        assert [g.game_id for g in left.games] == [2]
        assert left.rejected == []


class TestPredictableGame:
    """What can be run on: only an audio source is required."""

    def test_an_unlabelled_game_is_still_predictable(self, archive):
        target = predictable_game(_game(archive=archive))

        assert target.audio_source.exists()
        assert target.fps == pytest.approx(59.94)
        assert target.points == ()

    def test_records_the_cut_the_proposal_belongs_to(self, archive):
        game = _game(archive=archive, cuts=(_cut("MAN", 1), _cut("ML", 2, points=0)))

        assert predictable_game(game, cut_id=2).cut_id == 2

    def test_defaults_to_the_best_cut(self, archive):
        game = _game(archive=archive, cuts=(_cut("VID", 1), _cut("MAN", 2)))

        assert predictable_game(game).cut_id == 2

    def test_carries_no_points_even_from_a_labelled_cut(self, archive):
        game = _game(archive=archive, cuts=(_cut("MAN"),))

        assert predictable_game(game).points == ()

    def test_a_game_with_neither_archive_nor_rush_says_what_to_do(self):
        with pytest.raises(UnusableGameError, match="archive"):
            predictable_game(_game())

    def test_falls_back_to_the_rushes(self, rushes):
        target = predictable_game(_game(rushes=rushes))

        assert target.audio_sources == rushes
        assert target.quality == RUSH_QUALITY

    def test_the_rushes_come_before_the_archive(self, archive, rushes):
        target = predictable_game(_game(archive=archive, rushes=rushes))

        assert target.quality == RUSH_QUALITY
        assert target.audio_sources == rushes

    def test_the_archive_stands_in_when_a_rush_is_missing(self, archive, rushes):
        rushes[0].unlink()

        target = predictable_game(_game(archive=archive, rushes=rushes))

        assert target.quality == "archive"
        assert len(target.audio_sources) == 1
        assert (target.trim_start, target.trim_end) == (0.0, None)

    def test_a_game_taken_from_a_longer_rush_is_read_cut_to_its_span(self, rushes):
        game = _game(rushes=rushes, trim_start=120.5, trim_end=3300.0)

        target = predictable_game(game)

        assert target.audio_sources == rushes
        assert (target.trim_start, target.trim_end) == (120.5, 3300.0)

    def test_training_still_refuses_a_game_cut_from_a_longer_rush(self, rushes):
        game = _game(rushes=rushes, trim_start=120.5, cuts=(_cut("MAN"),))

        catalog = build_catalog([game], quality=RUSH_QUALITY)

        assert catalog.games == []
        assert "longer rush" in catalog.rejected[0].reason

    def test_an_incomplete_rush_set_is_refused(self, rushes):
        rushes[0].unlink()

        with pytest.raises(UnusableGameError, match="rush"):
            predictable_game(_game(rushes=rushes))

    def test_the_rushes_can_be_asked_for_explicitly(self, archive, rushes):
        target = predictable_game(
            _game(archive=archive, rushes=rushes), quality=RUSH_QUALITY
        )

        assert target.audio_sources == rushes
