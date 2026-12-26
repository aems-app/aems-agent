"""The pages of AEMS's test of the same name, read by the agent.

Defect class: THE SMALL DRAWING OF A VERY LARGE PAGE HAD NO SIZE LIMIT (1226G-READING-5).

To tell whether a white or a pale word is seen, the page is drawn small, at 36 dots per inch. Every
other drawing of a whole page is kept within 10 000 pixels; this one was not. A page can say that its
unit is larger than 1/72 inch (/UserUnit), and one such page with a white table header took 1.4 GB.

Defect class: A PAGE TOO LONG FOR ONE DOT PER INCH WAS DRAWN OVER THE LIMIT (1226H-READING-2).

The limit was kept by drawing with fewer whole dots per inch, and never fewer than one. A page
longer than 720 000 points (an A4 page with a unit above 855) is over the limit at one dot per inch.
"""

from types import SimpleNamespace
from typing import Any

import fitz  # PyMuPDF
import pytest

from aems_agent import invisible_text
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
# With these units the strip is 842 000 and 1 684 000 points long: over the limit at one dot per inch.
_UNITS_TOO_LARGE_FOR_ONE_DOT = (1000, 2000)
_ROW = (4, 790, 76, 800)
_GREY = (0.8, 0.8, 0.8)


def _strip(colour: Any, ground: Any, rotation: int = 0, unit: int = _UNIT) -> Any:
    """A very long page with a plain line at its top and words on a bar at its far end."""
    document = fitz.open()
    page = document.new_page(width=_WIDTH, height=_HEIGHT)
    page.insert_text((6, 20), _PLAIN, fontsize=4)
    _bar(page, ground, _ROW)
    page.insert_text((6, 797), _WORDS, fontsize=4, color=colour)
    document.xref_set_key(page.xref, "UserUnit", str(unit))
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


@pytest.mark.parametrize("unit", [_UNIT, *_UNITS_TOO_LARGE_FOR_ONE_DOT])
@pytest.mark.parametrize("colour", [_WHITE, _GREY], ids=["white words", "pale words"])
def test_no_drawing_of_a_very_large_page_is_over_the_limit(
    monkeypatch: pytest.MonkeyPatch, colour: Any, unit: int
) -> None:
    page = _strip(colour, _BLUE, unit=unit)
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


@pytest.mark.parametrize("unit", _UNITS_TOO_LARGE_FOR_ONE_DOT)
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_a_page_too_long_for_one_dot_per_inch_is_read_as_any_other(
    rotation: int, unit: int
) -> None:
    """The small drawing has less than one dot per inch there, and is asked in its own pixels."""
    seen = _read(_strip(_WHITE, _BLUE, rotation, unit))
    assert _PLAIN in seen and _WORDS in seen
    for colour in (_WHITE, _GREY, _BLACK):
        hidden = _read(_strip(colour, colour, rotation, unit))
        assert _PLAIN in hidden and _WORDS not in hidden


@pytest.mark.parametrize("size", [(595, 842), (842, 1191), (1190, 1684), (14_400, 400)])
def test_the_small_drawing_of_an_ordinary_page_is_as_before(size: tuple[int, int]) -> None:
    """36 dots per inch, and half a pixel for every point."""
    from aems_agent.invisible_text import _DrawnPage

    page = fitz.open().new_page(width=size[0], height=size[1])
    page.insert_text((72, 72), _PLAIN)
    small = _DrawnPage(page)._small
    assert (small.width, small.height) == (round(size[0] / 2), round(size[1] / 2))


class _Sheet:
    """A page that only tells how it was asked to be drawn."""

    def __init__(self, width: float, height: float) -> None:
        self.rect = SimpleNamespace(width=width, height=height)
        self.asked: dict[str, Any] = {}

    def get_pixmap(self, **how: Any) -> None:
        self.asked = how


@pytest.mark.parametrize(("longest", "dpi"), [(842, 36), (20_000, 36), (72_000, 10), (720_000, 1)])
def test_a_page_that_fits_at_whole_dots_per_inch_is_drawn_with_them(longest: int, dpi: int) -> None:
    sheet = _Sheet(100, longest)
    invisible_text._whole_page_pixmap(sheet, 36, alpha=False)
    assert sheet.asked == {"dpi": dpi, "alpha": False}
    assert invisible_text._whole_page_scale(sheet, 36) == dpi / 72


def test_a_page_too_long_for_one_dot_per_inch_is_drawn_by_a_fraction_of_it() -> None:
    sheet = _Sheet(1_440_000, 100)
    invisible_text._whole_page_pixmap(sheet, 36, alpha=False)
    assert set(sheet.asked) == {"matrix", "alpha"}
    assert sheet.asked["matrix"].a == sheet.asked["matrix"].d == LIMIT / 1_440_000
    assert invisible_text._whole_page_scale(sheet, 36) == LIMIT / 1_440_000
