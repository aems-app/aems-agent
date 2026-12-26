"""The pages of AEMS's test of the same name, read by the agent.

Defect class: THE SMALL DRAWING OF A VERY LARGE PAGE HAD NO SIZE LIMIT (1226G-READING-5).

To tell whether a white or a pale word is seen, the page is drawn small, at 36 dots per inch. Every
other drawing of a whole page is kept within 10 000 pixels; this one was not. A page can say that its
unit is larger than 1/72 inch (/UserUnit), and one such page with a white table header took 1.4 GB.
"""

from typing import Any

import fitz  # PyMuPDF
import pytest

from tests.test_typed_page_read_as_the_server import (
    _BLACK,
    _BLUE,
    _PLAIN,
    _WHITE,
    _WORDS,
    _bar,
    _read,
)

LIMIT = 10_000
# A narrow strip, so that the drawing is small in bytes before and after: 2 400 x 25 260 points.
_UNIT, _WIDTH, _HEIGHT = 30, 80, 842
_ROW = (4, 790, 76, 800)
_GREY = (0.8, 0.8, 0.8)


def _strip(colour: Any, ground: Any, rotation: int = 0) -> Any:
    """A very long page with a plain line at its top and words on a bar at its far end."""
    document = fitz.open()
    page = document.new_page(width=_WIDTH, height=_HEIGHT)
    page.insert_text((6, 20), _PLAIN, fontsize=4)
    _bar(page, ground, _ROW)
    page.insert_text((6, 797), _WORDS, fontsize=4, color=colour)
    document.xref_set_key(page.xref, "UserUnit", str(_UNIT))
    page.set_rotation(rotation)
    return fitz.open("pdf", document.tobytes())[0]


def _sides_drawn(monkeypatch: pytest.MonkeyPatch, page: Any) -> list[int]:
    """The longest side, in pixels, of every drawing the page is asked for while it is read."""
    drawn: list[int] = []
    draw = page.get_pixmap

    def _measured(*args: Any, **how: Any) -> Any:
        pixmap = draw(*args, **how)
        drawn.append(max(pixmap.width, pixmap.height))
        return pixmap

    monkeypatch.setattr(page, "get_pixmap", _measured)
    _read(page)
    return drawn


@pytest.mark.parametrize("colour", [_WHITE, _GREY], ids=["white words", "pale words"])
def test_no_drawing_of_a_very_large_page_is_over_the_limit(
    monkeypatch: pytest.MonkeyPatch, colour: Any
) -> None:
    page = _strip(colour, _BLUE)
    assert max(page.rect.width, page.rect.height) * 36 / 72 > LIMIT, "the page is not large enough"

    drawn = _sides_drawn(monkeypatch, page)

    assert drawn, "nothing was drawn: adapt this test"
    assert max(drawn) <= LIMIT


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_white_words_at_the_far_end_of_a_very_large_page_are_read(rotation: int) -> None:
    """The smaller drawing is asked in its own pixels, not in those of 36 dots per inch."""
    read = _read(_strip(_WHITE, _BLUE, rotation))
    assert _PLAIN in read and _WORDS in read


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(
    ("colour", "ground"),
    [(_GREY, _GREY), (_WHITE, _WHITE), (_BLACK, _BLACK)],
    ids=["grey on grey", "white on white", "black on black"],
)
def test_hidden_words_at_the_far_end_of_a_very_large_page_stay_out(
    colour: Any, ground: Any, rotation: int
) -> None:
    page = _strip(colour, ground, rotation)
    assert _WORDS in page.get_text()
    read = _read(page)
    assert _PLAIN in read and _WORDS not in read


@pytest.mark.parametrize("size", [(595, 842), (842, 1191), (1190, 1684), (14_400, 400)])
def test_the_small_drawing_of_an_ordinary_page_is_as_before(size: tuple[int, int]) -> None:
    """36 dots per inch, and half a pixel for every point."""
    from aems_agent.invisible_text import _DrawnPage

    page = fitz.open().new_page(width=size[0], height=size[1])
    page.insert_text((72, 72), _PLAIN)
    small = _DrawnPage(page)._small
    assert (small.width, small.height) == (round(size[0] / 2), round(size[1] / 2))
