"""The theme of a channel: colours, shape and where the scoreboard sits."""

import pytest
from model_bakery import baker
from PIL import Image

from jugger_video_manipulation.overlay_render import (
    PANEL,
    Style,
    Team,
    draw_scoreboard,
)
from jugger_video_manipulation.overlay_theme import parse_colour, theme_from
from jugger_video_manipulation.scoreboard import BoardState


class TestParsing:
    def test_nothing_is_the_default_look(self):
        theme = theme_from({})
        assert theme.style == Style()
        assert theme.position == "bottom"

    def test_not_a_dict_is_the_default_look(self):
        assert theme_from("nope").style == Style()
        assert theme_from(None).style == Style()

    def test_a_colour_is_read_from_hex_or_a_list(self):
        assert parse_colour("#102030") == (16, 32, 48, 255)
        assert parse_colour("#10203040") == (16, 32, 48, 64)
        assert parse_colour([1, 2, 3]) == (1, 2, 3, 255)

    @pytest.mark.parametrize("bad", ["red", "#12", "#gggggg", [1, 2], [300, 0, 0], 5])
    def test_a_bad_colour_is_ignored(self, bad):
        assert theme_from({"panel": bad}).style.panel == PANEL

    def test_the_theme_sets_colours_sizes_and_placement(self):
        theme = theme_from(
            {
                "panel": "#ff0000",
                "margin": 80,
                "align": "left",
                "position": "top",
                "radius": -3,
                "unknown": 1,
            }
        )
        assert theme.style.panel == (255, 0, 0, 255)
        assert theme.style.margin == 80
        assert theme.style.align == "left"
        assert theme.style.radius == Style().radius
        assert theme.position == "top"


class TestEdge:
    def test_an_item_is_centred_left_or_right(self):
        assert Style().left_edge(1000, 200) == 400
        assert Style(align="left").left_edge(1000, 200) == Style().margin
        assert Style(align="right").left_edge(1000, 200) == 1000 - 200 - Style().margin


class TestDrawing:
    state = BoardState(start=0, end=1, left="a", right="b", left_score=1, right_score=2)
    size = (960, 540)

    def draw(self, style: Style) -> Image.Image:
        return draw_scoreboard(
            self.state,
            {"a": Team("A"), "b": Team("B")},
            style=style,
            show_logos=False,
            show_history=False,
            size=self.size,
        )

    def test_the_default_bar_is_centred_and_the_left_one_is_not(self):
        centred = self.draw(Style()).getbbox()
        left = self.draw(Style(align="left")).getbbox()
        assert abs((centred[0] + centred[2]) / 2 - self.size[0] / 2) < 3
        assert left[0] < centred[0]

    def test_the_theme_colours_the_panel(self):
        image = self.draw(Style(panel=(255, 0, 0, 255)))
        x0, y0, x1, y1 = image.getbbox()
        assert image.getpixel((x0 + 6, (y0 + y1) // 2))[:3] == (255, 0, 0)


class TestCard:
    def card(self, style: Style, **kwargs):
        from jugger_video_manipulation.overlay_render import draw_title_card

        return draw_title_card(
            Team("A"), Team("B"), style=style, size=(480, 270), **kwargs
        )

    def test_the_flat_ground_is_the_themes(self):
        image = self.card(Style(card_ground=(1, 2, 3, 255)))
        assert image.getpixel((2, 2)) == (1, 2, 3, 255)

    def test_the_veil_over_a_frame_is_the_themes(self):
        frame = Image.new("RGB", (480, 270), (200, 200, 200))
        light = self.card(Style(card_tint=(0, 0, 0, 0)), background=frame)
        dark = self.card(Style(card_tint=(0, 0, 0, 255)), background=frame)
        assert light.getpixel((2, 2))[:3] == (200, 200, 200)
        assert dark.getpixel((2, 2))[:3] == (0, 0, 0)

    def test_the_names_take_the_ink(self):
        # The names sit under the logos, which have colours of their own.
        image = self.card(Style(ink=(255, 0, 0, 255)), transparent=True)
        names = image.crop((0, 162, 480, 190))
        solid = [p for p in names.getdata() if p[3] > 200]
        assert solid
        assert all(p[:3] == (255, 0, 0) for p in solid)

    def test_a_theme_may_set_the_card_colours(self):
        theme = theme_from({"card_ground": "#010203"})
        assert theme.style.card_ground == (1, 2, 3, 255)


@pytest.mark.django_db()
class TestChannelTheme:
    def test_a_channel_keeps_its_theme(self):
        channel = baker.make("core.YTChannel", theme={"align": "right"})
        channel.refresh_from_db()
        assert theme_from(channel.theme).style.align == "right"

    def test_the_cut_names_the_channel_that_dresses_it(self):
        from core.models.render_queue.overlay import _context_for

        channel = baker.make(
            "core.YTChannel", theme={"align": "left", "position": "top"}
        )

        context = _context_for({"channel": channel.pk}, None, (1920, 1080))

        assert context.style.align == "left"
        assert context.position == "top"

    def test_without_any_channel_it_is_the_default_look(self):
        from core.models.render_queue.overlay import _context_for

        assert _context_for({}, None, (1920, 1080)).style == Style()

    def test_a_cut_that_names_no_channel_takes_the_default_one(self):
        from core.models.render_queue.overlay import _context_for

        baker.make("core.YTChannel", name="A", theme={"align": "right"})
        baker.make("core.YTChannel", name="B", is_default=True, theme={"align": "left"})

        assert _context_for({}, None, (1920, 1080)).style.align == "left"
        assert _context_for({"channel": 999999}, None, (1920, 1080)).style.align == (
            "left"
        )
