"""A typed page is sent with the words AEMS grades when it reads the file itself.

Agent 0.5.6 left out white, tiny, covered and invisible words. AEMS also leaves out black words
on black and white words on a picture, and keeps bold headings and white words on a colour
(``get_page_text_excluding_invisible`` in its pdf/invisible_text.py, release 17). So a line in
black on a black bar reached the model through the agent and not on the server (AEMS
1225G-READING-4). The pages here are those of AEMS's own test, so that both read a page alike.
"""

from collections.abc import Callable
from typing import Any

import fitz  # PyMuPDF
import pytest

from aems_agent.invisible_text import is_invisible_span, text_a_reader_sees

_PLAIN = "Jamvikt ger momentet"
_WORDS = "Rorelsen sker i planet 5"
_WHITE, _BLACK, _BLUE = (1, 1, 1), (0, 0, 0), (0.1, 0.3, 0.7)
Draw = Callable[[Any], None]


def _page(draw: Draw, rotation: int = 0) -> Any:
    page = fitz.open().new_page(width=595, height=842)
    page.insert_text((72, 72), _PLAIN)
    draw(page)
    page.set_rotation(rotation)
    return fitz.open("pdf", page.parent.tobytes())[0]


def _read(page: Any) -> str:
    return text_a_reader_sees(page)


def _write(page: Any, colour: Any, **look: Any) -> None:
    page.insert_text((72, 200), _WORDS, color=colour, **look)


def _bar(page: Any, colour: Any, box: tuple[float, float, float, float]) -> None:
    page.draw_rect(box, color=None, fill=colour)


ROW = (60, 185, 400, 206)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("font", ["hebo", "tibo", "hebi", "cobo"])
def test_no_bold_heading_is_lost(font: str, rotation: int) -> None:
    headings = [f"Uppgift {number}" for number in range(1, 9)]

    def _headings(page: Any) -> None:
        for column, size in enumerate((12, 14, 16, 18, 20)):
            for row, heading in enumerate(headings):
                place = (40 + 105 * column + 3.3 * (row % 5), 110 + 37.7 * row)
                page.insert_text(place, heading, fontsize=size, fontname=font)

    read = _read(_page(_headings, rotation))
    assert {heading: read.count(heading) for heading in headings} == dict.fromkeys(headings, 5)


SEEN: dict[str, Draw] = {
    "table header": lambda page: (_bar(page, _BLUE, ROW), _write(page, _WHITE)),
    "small table header": lambda page: (_bar(page, _BLUE, ROW), _write(page, _WHITE, fontsize=7)),
    "bold table header": lambda page: (
        _bar(page, _BLUE, ROW),
        _write(page, _WHITE, fontname="hebo"),
    ),
    "on orange": lambda page: (_bar(page, (1, 0.6, 0), ROW), _write(page, _WHITE)),
    "on black": lambda page: (_bar(page, _BLACK, ROW), _write(page, _WHITE)),
    "upwards": lambda page: (
        _bar(page, _BLUE, (185, 60, 206, 300)),
        page.insert_text((200, 290), _WORDS, color=_WHITE, rotate=90),
    ),
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("draw", SEEN.values(), ids=SEEN.keys())
def test_white_words_on_a_colour_are_read(draw: Draw, rotation: int) -> None:
    assert _WORDS in _read(_page(draw, rotation))


def _under_a_box_with_other_words(page: Any) -> None:
    _write(page, _WHITE)
    _bar(page, _BLUE, ROW)
    page.insert_text((72, 200), "En annan rubrik i raden", color=_BLACK)


def _under_a_heading(page: Any) -> None:
    _bar(page, _BLACK, ROW)
    _write(page, _BLACK)
    page.insert_text((150, 200), "Rubrik", color=_WHITE)


HIDDEN: dict[str, Draw] = {
    "white on white": lambda page: _write(page, _WHITE),
    "white on almost white": lambda page: (_bar(page, (1, 1, 0.85), ROW), _write(page, _WHITE)),
    "white on a white row": lambda page: (
        _bar(page, _BLUE, (50, 150, 450, 250)),
        _bar(page, _WHITE, ROW),
        _write(page, _WHITE),
    ),
    "white with a line through it": lambda page: (
        _write(page, _WHITE),
        page.draw_line((60, 196), (400, 196), color=_BLACK, width=1),
    ),
    "white, half of it on a colour": lambda page: (
        _bar(page, _BLUE, (60, 185, 130, 206)),
        _write(page, _WHITE),
    ),
    "white under a box": lambda page: (_write(page, _WHITE), _bar(page, _BLUE, ROW)),
    "white under a box with other words": _under_a_box_with_other_words,
    "black on black": lambda page: (_bar(page, _BLACK, ROW), _write(page, _BLACK)),
    "black on a thin black bar": lambda page: (
        _bar(page, _BLACK, (60, 192, 400, 200)),
        _write(page, _BLACK),
    ),
    "black with a line through it": lambda page: (
        _bar(page, _BLACK, ROW),
        _write(page, _BLACK),
        page.draw_line((60, 196), (400, 196), color=(0.25,) * 3, width=0.4),
    ),
    "black, most of it on black": lambda page: (
        _bar(page, _BLACK, (60, 185, 170, 206)),
        _write(page, _BLACK),
    ),
    "black under a heading": _under_a_heading,
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("draw", HIDDEN.values(), ids=HIDDEN.keys())
def test_hidden_words_stay_out(draw: Draw, rotation: int) -> None:
    page = _page(draw, rotation)
    assert _WORDS in page.get_text()
    read = _read(page)
    assert _PLAIN in read and _WORDS not in read


_LINE = "Momentjamvikt kring punkten A ger att kraften blir lika med halva lasten"


def _white_sheet(page: Any) -> None:
    _bar(page, _WHITE, (0, 0, 595, 842))
    page.insert_text((72, 72), _PLAIN)


GROUND: dict[str, Draw] = {"paper": lambda page: None, "white sheet": _white_sheet}


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("ground", GROUND.values(), ids=GROUND.keys())
@pytest.mark.parametrize("is_first", [True, False], ids=["under it", "over it"])
@pytest.mark.parametrize("colour", [_BLACK, (0, 0, 0.5)], ids=["black", "dark blue"])
def test_the_strokes_of_an_ordinary_line_do_not_show_white_words(
    colour: Any, is_first: bool, ground: Draw, rotation: int
) -> None:
    """What stands dark beside the white letters is another text, and no reader sees them."""

    def _lines(page: Any) -> None:
        ground(page)
        for row in range(36):
            size, x, y = (7 + row % 6, 72 + 5.7 * row, 100 + 20 * row)
            hidden = {"color": _WHITE, "fontsize": size, "fontname": ("helv", "tiro")[row % 2]}
            if is_first:
                page.insert_text((x, y), _WORDS, **hidden)
            page.insert_text((72, y), _LINE, color=colour)
            if not is_first:
                page.insert_text((x, y), _WORDS, **hidden)

    read = _read(_page(_lines, rotation))
    assert (read.count(_LINE), read.count(_WORDS)) == (36, 0)


def _strokes(page: Any) -> None:
    for number in range(40):
        page.draw_line((70 + 5 * number, 186), (70 + 5 * number, 204), color=_BLACK, width=1)


def _outlined_words(page: Any) -> None:
    """The stems of letters that a program has saved as filled shapes."""
    for number in range(50):
        left = 70 + 3.5 * number + number % 3
        page.draw_rect((left, 191, left + 1.1, 200), color=None, fill=_BLACK)


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("ground", GROUND.values(), ids=GROUND.keys())
@pytest.mark.parametrize("draw", [_strokes, _outlined_words])
def test_drawn_strokes_do_not_show_white_words(draw: Draw, ground: Draw, rotation: int) -> None:
    page = _page(lambda page: (ground(page), _write(page, _WHITE), draw(page)), rotation)
    assert _WORDS not in _read(page)


def test_a_short_white_answer_under_a_bold_heading_stays_out() -> None:
    def _headings(page: Any) -> None:
        for row in range(36):
            page.insert_text((72 + 3.1 * row, 100 + 20 * row), "42", color=_WHITE, fontsize=6)
            page.insert_text((72, 100 + 20 * row), _LINE, fontname="hebo", fontsize=14)

    assert "42" not in _read(_page(_headings))


def _drawn_twice(page: Any) -> None:
    _bar(page, _BLUE, ROW)
    _write(page, _WHITE)
    page.insert_text((72.3, 200), _WORDS, color=_WHITE)


def _close_to_other_words(page: Any) -> None:
    _bar(page, _BLUE, ROW)
    page.insert_text((60, 200), "a)", color=_BLACK, fontname="heit", fontsize=13)
    _write(page, _WHITE)
    page.insert_text((72, 189), _PLAIN, color=_BLACK)


def _with_a_text_layer_over_it(page: Any) -> None:
    _bar(page, _BLUE, ROW)
    _write(page, _WHITE)
    page.insert_text((72, 200), "Rorelsen i planet", render_mode=3)


@pytest.mark.parametrize("draw", [_drawn_twice, _close_to_other_words, _with_a_text_layer_over_it])
def test_other_words_nearby_do_not_hide_a_white_heading(draw: Draw) -> None:
    assert _WORDS in _read(_page(draw))


def _picture(page: Any, box: tuple[float, float, float, float]) -> None:
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 60))
    pixmap.clear_with(40)
    page.insert_image(box, pixmap=pixmap, keep_proportion=False)


def _on_a_figure(page: Any) -> None:
    _picture(page, ROW)
    _write(page, _WHITE)


def _beside_a_photo(page: Any) -> None:
    _picture(page, (60, 300, 400, 700))
    _bar(page, _BLUE, ROW)
    _write(page, _WHITE)


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("draw", [_on_a_figure, _beside_a_photo], ids=["on a figure", "by a photo"])
def test_what_is_on_a_picture_or_by_a_large_photo_is_read_as_before(
    draw: Draw, rotation: int
) -> None:
    """A scanner's own text can lie on or beside the picture, so such a page must not gain words."""
    assert _WORDS not in _read(_page(draw, rotation))


def test_a_black_bullet_and_a_leaning_white_heading_are_read() -> None:
    def _list(page: Any) -> None:
        for row in range(40):
            page.insert_text((72 + 0.31 * row, 100 + 17.3 * row), "\u2022", fontname="hebo")
        _bar(page, _BLUE, (300, 85, 590, 800))
        for row in range(20):
            place = (310 + 0.31 * row, 100 + 34.6 * row)
            page.insert_text(place, _WORDS, color=_WHITE, fontname="heit", fontsize=8 + row % 5)

    read = _read(_page(_list))
    assert (read.count("\u2022") + read.count("\u00b7"), read.count(_WORDS)) == (40, 20)


def test_a_page_that_cannot_be_drawn_loses_no_more_than_on_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _page(SEEN["table header"])
    monkeypatch.setattr(page, "get_bboxlog", lambda: 1 / 0)
    assert _read(page).strip() == _PLAIN


def test_a_page_whose_colours_cannot_be_looked_at_keeps_its_black_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _page(HIDDEN["black on black"])
    monkeypatch.setattr(page, "get_pixmap", lambda **_look: 1 / 0)
    assert _WORDS in _read(page)


def test_a_page_that_is_drawn_without_colours_keeps_its_black_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _page(HIDDEN["black on black"])
    grey = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 10, 10))
    monkeypatch.setattr(page, "get_pixmap", lambda **_look: grey)
    assert _WORDS in _read(page)


def test_text_without_a_colour_is_kept() -> None:
    assert not is_invisible_span({"text": _WORDS})
    assert not is_invisible_span({"text": _WORDS}, (255, 255, 255))


def test_an_ordinary_page_is_looked_at_once_and_small(monkeypatch: pytest.MonkeyPatch) -> None:
    """Black words need the colour behind them. A sharp drawing costs time on every typed page."""
    page = _page(lambda page: page.insert_text((72, 200), "The rope is stiff."))
    looked: list[Any] = []
    draw = page.get_pixmap
    monkeypatch.setattr(page, "get_pixmap", lambda **look: (looked.append(look), draw(**look))[1])
    assert "stiff" in _read(page)
    assert [look["dpi"] for look in looked] == [36]


def test_a_page_with_nothing_left_out_is_sent_as_it_is_read() -> None:
    page = _page(SEEN["table header"])
    assert _read(page) == page.get_text("text")
