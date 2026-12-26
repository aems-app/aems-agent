"""The pages of AEMS's test of the same name, read by the agent.

Defect classes: THE FILTER LOOKED AT THE WRONG PLACE OF A TURNED PAGE WITH ITS OWN UNIT
(1226F-READING-6) and ASKED THE DRAWN PAGE FOR ITS SIZE AT EVERY PIXEL (1226F-READING-2).

A page can say that its unit is not 1/72 inch (/UserUnit). ``rotation_matrix`` shifts by the size of
the page without that unit, so on a turned page the colour beside a word was read somewhere else:
white words on a bar were lost and black words on a black bar were let through.

The size of a pixmap is a slow question in PyMuPDF. It was asked for every pixel and the turn of the
page for every letter: a page of white text on a dark ground took seconds to read.
"""

from collections import Counter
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
    ROW,
    Draw,
    _bar,
    _read,
    _write,
)

CROP = (20, 30, 575, 822)


def _page(draw: Draw, rotation: int, unit: float | None, crop: Any = None) -> Any:
    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 72), _PLAIN)
    draw(page)
    if crop:
        page.set_cropbox(fitz.Rect(*crop))
    if unit:
        document.xref_set_key(page.xref, "UserUnit", str(unit))
    page.set_rotation(rotation)
    return fitz.open("pdf", document.tobytes())[0]


@pytest.mark.parametrize("crop", [None, CROP], ids=["whole", "cropped"])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("unit", [2, 0.5])
def test_a_turned_page_with_its_own_unit_is_looked_at_in_the_right_place(
    unit: float, rotation: int, crop: Any
) -> None:
    seen = _page(lambda page: (_bar(page, _BLUE, ROW), _write(page, _WHITE)), rotation, unit, crop)
    hidden = _page(
        lambda page: (_bar(page, _BLACK, ROW), _write(page, _BLACK)), rotation, unit, crop
    )
    assert _WORDS in _read(seen)
    assert _WORDS in hidden.get_text() and _WORDS not in _read(hidden)


@pytest.mark.parametrize("crop", [None, CROP], ids=["whole", "cropped"])
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_a_page_with_the_usual_unit_is_turned_as_before(rotation: int, crop: Any) -> None:
    page = _page(lambda page: None, rotation, None, crop)
    assert invisible_text._turn_of(page) == pytest.approx(tuple(page.rotation_matrix))


class _Counted:
    """A pixmap that counts what it is asked."""

    def __init__(self, pixmap: Any, asked: Counter[str]) -> None:
        self._pixmap, self._asked = pixmap, asked

    def __getattr__(self, name: str) -> Any:
        self._asked[name] += 1
        return getattr(self._pixmap, name)


def _questions(lines: int, monkeypatch: pytest.MonkeyPatch) -> tuple[str, Counter[str]]:
    """What reading a dark page with ``lines`` lines of white text asks its pixmaps and the page."""

    def _dark(page: Any) -> None:
        _bar(page, (0.1, 0.1, 0.15), (0, 0, 595, 842))
        for row in range(lines):
            page.insert_text((60, 100 + 16 * row), f"{_WORDS} {row}", color=_WHITE)

    page = _page(_dark, 90, None)
    asked: Counter[str] = Counter()
    draw = page.get_pixmap
    turn = type(page).rotation_matrix
    with monkeypatch.context() as patch:
        patch.setattr(page, "get_pixmap", lambda **how: _Counted(draw(**how), asked))
        patch.setattr(
            type(page),
            "rotation_matrix",
            property(lambda self: (asked.update(["rotation_matrix"]), turn.fget(self))[1]),
        )
        return _read(page), asked


def test_the_drawn_page_is_not_asked_more_for_more_letters(monkeypatch: pytest.MonkeyPatch) -> None:
    few, asked_for_few = _questions(3, monkeypatch)
    many, asked_for_many = _questions(40, monkeypatch)
    assert (few.count(_WORDS), many.count(_WORDS)) == (3, 40)
    assert asked_for_many == asked_for_few
