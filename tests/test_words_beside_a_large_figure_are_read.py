"""The pages of AEMS's test of the same name, read by the agent.

Defect class: VISIBLE WORDS BESIDE A LARGE FIGURE WERE NOT READ (1226F-READING-4).

The repair of the lost bold and white words stopped for the whole page when its pictures covered a
quarter of it, to leave a scan alone. A report page with a figure of that size is ordinary, and its
headings and the header of its table were still lost. A page is now left alone when it is the
picture of a paper: its words lie on its pictures, as a scanner's text does.
"""

from typing import Any

import fitz  # PyMuPDF
import pytest

from tests.test_typed_page_read_as_the_server import (
    _BLUE,
    _PLAIN,
    _WHITE,
    _WORDS,
    Draw,
    _bar,
    _page,
    _read,
)

_HEADINGS = [f"Uppgift {number}" for number in range(1, 9)]
_BODY = "Normalspanningen i stangen foljer av kraften och tvarsnittets area. "
_READ_BY_A_SCANNER = "Uppgift svar sigma F A MPa enligt figur"


def _drawing(width: int, height: int) -> Any:
    """A picture with strokes on paper, as a figure or a scanned sheet has."""
    pixmap = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, width, height))
    pixmap.clear_with(255)
    for row in range(10, height - 4, 23):
        pixmap.set_rect(fitz.IRect(12, row, width - 30 - row % 50, row + 3), (40,))
    return pixmap


def _header_and_headings(page: Any) -> None:
    _bar(page, _BLUE, (60, 40, 300, 61))
    page.insert_text((72, 55), _WORDS, color=_WHITE)
    for row, heading in enumerate(_HEADINGS):
        place = (330 + 3.3 * (row % 5), 60 + 24 * row)
        page.insert_text(place, heading, fontname="hebo", fontsize=12 + 2 * (row % 4))


def _report_page(share: float) -> Draw:
    """A typed page whose figure fills ``share`` of it and touches none of its words."""

    def _draw(page: Any) -> None:
        _header_and_headings(page)
        height = share * 595 * 842 / 535
        box = (30, 832 - height, 565, 832)
        page.insert_image(box, pixmap=_drawing(535, int(height)), keep_proportion=False)
        page.insert_textbox((60, 80, 300, 832 - height - 5), _BODY * 2, fontsize=9)

    return _draw


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("share", [0.24, 0.26, 0.4, 0.6])
def test_headings_and_a_table_header_beside_a_figure_are_read(share: float, rotation: int) -> None:
    read = _read(_page(_report_page(share), rotation))
    assert {heading: read.count(heading) for heading in _HEADINGS} == dict.fromkeys(_HEADINGS, 1)
    assert _WORDS in read


def _sheet_with_margins(share: float, how: dict[str, Any]) -> Draw:
    """The picture of a paper on ``share`` of the page, with what the scanner read written on it."""

    def _draw(page: Any) -> None:
        side = (1 - share**0.5) / 2
        left, top = side * 595, side * 842
        box = (left, top, 595 - left, 842 - top)
        page.insert_image(box, pixmap=_drawing(400, 560), keep_proportion=False)
        for row in range(int((box[3] - box[1] - 30) / 25)):
            place = (left + 10, top + 20 + 25 * row)
            page.insert_text(place, f"{_READ_BY_A_SCANNER} {row}", fontsize=10, **how)
        # What stands on the paper beside the picture.
        _bar(page, _BLUE, (60, 10, 300, 31))
        page.insert_text((72, 25), _WORDS, color=_WHITE)
        page.insert_text((320, 25), "Blad 3", fontname="hebo", fontsize=14)

    return _draw


SCANNER_TEXT: dict[str, dict[str, Any]] = {
    "white": {"color": _WHITE},
    "not drawn": {"render_mode": 3},
    "clear": {"fill_opacity": 0},
}


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("share", [0.3, 0.5, 0.65, 0.78])
@pytest.mark.parametrize("how", SCANNER_TEXT.values(), ids=SCANNER_TEXT.keys())
def test_the_picture_of_a_paper_gains_no_words(
    how: dict[str, Any], share: float, rotation: int
) -> None:
    """Most words lie on the picture: the page is a scan, and it is read as before."""
    read = _read(_page(_sheet_with_margins(share, how), rotation))
    assert _WORDS not in read
    if how == SCANNER_TEXT["white"]:
        assert _READ_BY_A_SCANNER not in read


def test_white_scanner_text_beside_the_picture_of_a_sheet_is_not_read() -> None:
    """A page with few words, half of them white on the paper beside a picture: nobody sees those."""

    def _draw(page: Any) -> None:
        page.insert_image((100, 300, 500, 800), pixmap=_drawing(400, 500), keep_proportion=False)
        for row in range(4):
            page.insert_text((60, 120 + 25 * row), f"{_READ_BY_A_SCANNER} {row}", color=_WHITE)

    read = _read(_page(_draw))
    assert _PLAIN in read and _READ_BY_A_SCANNER not in read
