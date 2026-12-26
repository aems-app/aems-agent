"""The pages of AEMS's test of the same name, read by the agent.

Defect class: WORDS NOBODY CAN SEE REACHED THE MODEL UNDER WHAT WAS PAINTED OVER THEM (1226F-READING-1).

A white or black word that the old rule leaves out is kept when another colour lies beside its
letters. The colour was taken from the drawn page alone, so what was painted over the words after
them passed for the ground they stand on: the gaps of a hatched box, the rules of a table, the bars
of a chart, a bar with a title. The page is drawn the same with and without such words.

The letters of a text were first joined into one area and dated by the first of them. A program that
paints box, words, box, words along a line (a highlight of LibreOffice, the inline backgrounds of
Chrome) puts the box of the next words beside the last letter, later than it, and the visible words
were left out. Each letter is judged alone, on its own middle half.
"""

from collections.abc import Callable
from typing import Any

import fitz  # PyMuPDF
import pytest

from tests.test_typed_page_read_as_the_server import (
    _BLACK,
    _BLUE,
    _PLAIN,
    _WHITE,
    _WORDS,
    ROW,
    SEEN,
    Draw,
    _bar,
    _page,
    _read,
    _write,
)

_GREY = (0.2, 0.2, 0.2)


def _lines(page: Any, step: float, width: float, colour: Any, count: int) -> None:
    shape = page.new_shape()
    for number in range(count):
        shape.draw_line((60 + step * number, 185), (60 + step * number, 206))
    shape.finish(color=colour, width=width)
    shape.commit()


def _chart(page: Any) -> None:
    shape = page.new_shape()
    for number in range(57):
        shape.draw_rect((60 + 6 * number, 185 - (number * 7) % 40, 65 + 6 * number, 206))
    shape.finish(color=None, fill=(0.31, 0.51, 0.74))
    shape.commit()


def _picture_of_lines(page: Any) -> None:
    """A hatching that a program has saved as a picture."""
    pixmap = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 340, 21))
    pixmap.clear_with(255)
    for column in range(0, 340, 3):
        pixmap.set_rect(fitz.IRect(column, 0, column + 2, 21), (50,))
    page.insert_image(ROW, pixmap=pixmap, keep_proportion=False)


def _line_by_line(page: Any, step: float, width: float) -> None:
    """A hatching whose every line is a drawing of its own."""
    for number in range(int(340 / step) + 1):
        place = 60 + step * number
        page.draw_line((place, 185), (place, 206), color=_GREY, width=width)


def _bar_by_bar(page: Any) -> None:
    for number in range(57):
        left = 60 + 6 * number
        _bar(page, (0.31, 0.51, 0.74), (left, 185 - (number * 7) % 40, left + 5, 206))


def _boxes_under(page: Any) -> None:
    """One box for each word, each painted after the words."""
    left = 72.0
    for word in _WORDS.split():
        right = left + fitz.get_text_length(f"{word} ", "helv", 11)
        _bar(page, _BLUE, (left, 187, right, 204))
        left = right


# What is painted over the words, after them.
OVER: dict[str, Draw] = {
    "a bar with a white title": lambda page: (
        _bar(page, _BLUE, ROW),
        page.insert_text((72, 200), "Tabell 1  Resultat och diskussion", color=_WHITE),
    ),
    "a table header with white rules": lambda page: (
        _bar(page, _BLUE, ROW),
        _lines(page, 5.7, 0.8, _WHITE, 60),
    ),
    "a hatched box": lambda page: _lines(page, 3, 2.0, _GREY, 114),
    "a wide hatching": lambda page: _lines(page, 6, 3.0, _GREY, 57),
    "the bars of a chart": _chart,
    "a box that is almost opaque": lambda page: page.draw_rect(
        ROW, color=None, fill=_BLUE, fill_opacity=0.9
    ),
    "a picture of lines": _picture_of_lines,
    "a hatched box drawn line by line": lambda page: _line_by_line(page, 3, 2.0),
    "a wide hatching drawn line by line": lambda page: _line_by_line(page, 6, 3.0),
    "the bars of a chart drawn bar by bar": _bar_by_bar,
    "a box for each word": _boxes_under,
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("over", OVER.values(), ids=OVER.keys())
def test_white_words_under_what_is_painted_later_stay_out(over: Draw, rotation: int) -> None:
    hidden = _page(lambda page: (_write(page, _WHITE), over(page)), rotation)
    without = _page(over, rotation)
    assert hidden.get_pixmap(dpi=100).samples == without.get_pixmap(dpi=100).samples
    assert _WORDS in hidden.get_text()
    read = _read(hidden)
    assert _PLAIN in read and _WORDS not in read


def _whole_pixels(place: float) -> float:
    """A browser paints the box of words from one whole pixel of 0.75 points to another."""
    return round(place / 0.75) * 0.75


def _box_then_words(
    pieces: list[tuple[str, str]], edge: Callable[[float], float], upwards: bool = False
) -> Draw:
    """The box of some words, the words, the box of the next words, those words, along one line."""

    def _draw(page: Any) -> None:
        start = 290.0 if upwards else 72.0
        for words, font in pieces:
            length = fitz.get_text_length(words, font, 11)
            if upwards:
                _bar(page, _BLUE, (187, edge(start - length), 204, edge(start)))
                page.insert_text((200, start), words, fontname=font, color=_WHITE, rotate=90)
                start -= length
            else:
                _bar(page, _BLUE, (edge(start), 187, edge(start + length), 204))
                page.insert_text((start, 200), words, fontname=font, color=_WHITE)
                start += length

    return _draw


# What a reader sees is still read: the ground is painted before the words, and what comes after
# them lies beside the letters.
SEEN_WITH_LATER_PAINT: dict[str, Draw] = {
    "an underlined header": lambda page: (
        _bar(page, _BLUE, ROW),
        _write(page, _WHITE),
        page.draw_line((72, 202), (200, 202), color=_WHITE, width=0.5),
    ),
    "rules between the rows": lambda page: (
        _bar(page, _BLUE, ROW),
        _write(page, _WHITE),
        page.draw_line((60, 185), (400, 185), color=_BLACK, width=1),
        page.draw_line((60, 206), (400, 206), color=_BLACK, width=1),
    ),
    "the bar of the next row": lambda page: (
        _bar(page, _BLUE, ROW),
        _write(page, _WHITE),
        _bar(page, (0.8, 0.8, 0.9), (60, 203, 400, 224)),
    ),
    # A highlight of LibreOffice: every change of type starts a text and a box of its own.
    "a box for each piece of a line, a bold word among them": _box_then_words(
        [("Rorelsen ", "helv"), ("sker", "hebo"), (" i planet 5", "helv")], float
    ),
    # Inline backgrounds of Chrome: the pieces are read as one text.
    "a box for each piece of one text": _box_then_words(
        [("Rorelsen ", "helv"), ("sker ", "helv"), ("i planet 5", "helv")], _whole_pixels
    ),
    "a box that begins on the last letter before it": _box_then_words(
        [("Rorelsen", "cour"), (" sker", "cour"), (" i", "cour"), (" planet 5", "cour")],
        _whole_pixels,
    ),
    "a box for each piece of a line that runs upwards": _box_then_words(
        [("Rorelsen ", "helv"), ("sker", "hebo"), (" i planet 5", "helv")], float, upwards=True
    ),
}


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("draw", SEEN_WITH_LATER_PAINT.values(), ids=SEEN_WITH_LATER_PAINT.keys())
def test_white_words_with_paint_beside_them_are_read(draw: Draw, rotation: int) -> None:
    assert _WORDS in _read(_page(draw, rotation))


def test_letters_the_page_does_not_date_one_by_one_follow_their_neighbours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The second letter of a ligature has no place of its own in the drawing order."""
    page = _page(SEEN["table header"])
    trace = page.get_texttrace()
    for text in trace:
        text["chars"] = text["chars"][::2]
    monkeypatch.setattr(page, "get_texttrace", lambda: trace)
    assert _WORDS in _read(page)


def test_a_letter_without_a_date_takes_that_of_the_letter_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not that of the first letter of its text: the box of its own piece is later than that one."""
    page = _page(SEEN_WITH_LATER_PAINT["a box for each piece of one text"])
    trace = page.get_texttrace()
    for text in trace:
        text["chars"] = text["chars"][::2]
    monkeypatch.setattr(page, "get_texttrace", lambda: trace)
    assert _WORDS in _read(page)


def test_a_first_letter_without_a_date_takes_that_of_the_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _page(SEEN["table header"])
    trace = page.get_texttrace()
    for text in trace:
        text["chars"] = text["chars"][1:]
    monkeypatch.setattr(page, "get_texttrace", lambda: trace)
    assert _WORDS in _read(page)


def test_a_bold_heading_with_a_line_under_it_is_read() -> None:
    def _headings(page: Any) -> None:
        for row in range(8):
            place = (72 + 3.3 * row, 110 + 37.7 * row)
            page.insert_text(place, f"Uppgift {row}", fontname="hebo", fontsize=12 + 2 * (row % 5))
            page.draw_line((72, place[1] + 2.5), (300, place[1] + 2.5), color=_BLACK, width=0.7)

    read = _read(_page(_headings))
    assert [read.count(f"Uppgift {row}") for row in range(8)] == [1] * 8


def test_words_almost_without_opacity_are_not_seen_on_a_ruled_header() -> None:
    """The white rules were drawn first, so they are a ground. The words on them are too clear to see."""

    def _faint(page: Any) -> None:
        _bar(page, _BLUE, ROW)
        _lines(page, 3, 0.8, _WHITE, 114)
        _write(page, _WHITE, fill_opacity=0.05)

    hidden = _page(_faint)
    assert _WORDS in hidden.get_text() and _WORDS not in _read(hidden)


def test_white_words_the_page_cannot_date_stay_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """Paint lies at the words and the page does not tell which came first: in doubt they are not read."""
    page = _page(SEEN["table header"])
    monkeypatch.setattr(page, "get_texttrace", lambda: [])
    read = _read(page)
    assert _PLAIN in read and _WORDS not in read
