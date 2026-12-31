"""Tests for ordering camera files from their names."""

from __future__ import annotations

import pytest

from jugger_video_manipulation import rush_names
from jugger_video_manipulation.rush_names import (
    GoProName,
    gopro_name,
    list_rushes,
    sort_rushes,
)


class TestGoProName:
    @pytest.mark.parametrize(
        ("name", "parsed"),
        [
            ("GX011179.MP4", GoProName(1179, "01")),
            ("GH030042.MP4", GoProName(42, "03")),
            ("gx021179.mp4", GoProName(1179, "02")),
            ("GXAB0007.MP4", GoProName(7, "AB")),  # looping
            ("GOPR0123.MP4", GoProName(123, "00")),  # HERO5, first chapter
            ("GP010123.MP4", GoProName(123, "01")),  # HERO5, second one
            # A card's files renamed `<card>_<name>`.
            ("terrain-3-samedi_GX021179.MP4", GoProName(1179, "02")),
            ("dm_26_GOPR0123.MP4", GoProName(123, "00")),
        ],
    )
    def test_reads_the_take_and_the_chapter(self, name, parsed):
        assert gopro_name(name) == parsed

    @pytest.mark.parametrize(
        "name", ["C0001.MP4", "GX01117.MP4", "GL011179.LRV", "4108 MH vs X.mp4"]
    )
    def test_anything_else_is_not_a_gopro_name(self, name):
        assert gopro_name(name) is None


class TestSortRushes:
    def test_a_take_reads_chapter_after_chapter(self):
        names = ["GX021180.MP4", "GX011180.MP4", "GX021179.MP4", "GX011179.MP4"]

        assert sort_rushes(names) == [
            "GX011179.MP4",
            "GX021179.MP4",
            "GX011180.MP4",
            "GX021180.MP4",
        ]

    def test_a_hero5_take_starts_with_its_gopr_file(self):
        assert sort_rushes(["GP020123.MP4", "GP010123.MP4", "GOPR0123.MP4"]) == [
            "GOPR0123.MP4",
            "GP010123.MP4",
            "GP020123.MP4",
        ]

    def test_other_names_come_after_in_natural_order(self):
        names = ["C0010.MP4", "GX011179.MP4", "C0002.MP4", "4108 MH vs X.mp4"]

        assert sort_rushes(names) == [
            "GX011179.MP4",
            "4108 MH vs X.mp4",
            "C0002.MP4",
            "C0010.MP4",
        ]


class TestListRushes:
    def test_lists_the_videos_without_looking_at_each_file(self, tmp_path, monkeypatch):
        for name in ("GX021179.MP4", "GX011179.MP4", "notes.txt", "C0001.mp4"):
            (tmp_path / name).write_bytes(b"x")
        (tmp_path / "GX011180.MP4").mkdir()  # a folder is no rush

        def _looked(*args, **kwargs):
            raise AssertionError("a file was looked at on its own")

        monkeypatch.setattr(rush_names.os, "stat", _looked)

        assert list_rushes(tmp_path) == ["GX011179.MP4", "GX021179.MP4", "C0001.mp4"]


class TestCardFolders:
    """A card unloaded whole keeps its files in a folder of their own."""

    def test_a_folder_keeps_its_gopro_order(self):
        names = ["b/GX021180.MP4", "a/GX011180.MP4", "b/GX011180.MP4", "GX011179.MP4"]

        assert sort_rushes(names) == [
            "GX011179.MP4",
            "a/GX011180.MP4",
            "b/GX011180.MP4",
            "b/GX021180.MP4",
        ]

    def test_files_one_folder_down_are_listed(self, tmp_path):
        (tmp_path / "carte").mkdir()
        (tmp_path / ".upload").mkdir()
        for name in (
            "GX011179.MP4",
            "carte/GX011180.MP4",
            "carte/GX011180.LRV",
            ".upload/X.MP4",
        ):
            (tmp_path / name).write_bytes(b"x")

        assert list_rushes(tmp_path) == ["GX011179.MP4", "carte/GX011180.MP4"]
