"""The pages of AEMS's test of the same name, read by the agent.

Defect class: DARK WORDS UNDER WHITE PAINT THAT IS NO FILLED BOX REACHED THE MODEL (1226H-READING-4).

Only filled boxes and blank pictures counted as covers of dark words. A thick white line, white
outlined bars set close, white drawn shapes (Type 3) and a white shading hide the words just as
well, and the words were read.

The boxes of such paint tell less than those of a filled box: a frame drawn round a text has a box
over it and covers nothing, and the letters of an odd font are drawn beside their boxes. So the
words stay out only when the page is drawn exactly the same without them.
"""

from typing import Any

import fitz  # PyMuPDF
import pytest

from aems_agent import invisible_text
from tests.test_typed_page_read_as_the_server import (
    _PLAIN,
    _WORDS,
    _read,
)
from tests.test_words_under_outlined_letters_stay_out import (
    _BLACK,
    Draw,
    _drawn_font,
    _page,
    _text,
)

_SHADING = (
    "<< /ShadingType 2 /ColorSpace /DeviceGray /Coords [0 0 595 0] "
    "/Function << /FunctionType 2 /Domain [0 1] /C0 [1] /C1 [1] /N 1 >> >>"
)
_FRAME = "q 0 G 1 w 40 560 400 120 re S Q\n"
_ODD_LETTERS = "aaaa aaa"


def _white_shapes(page: Any) -> str:
    _drawn_font(page, ("-100 -600 800 2000 re f", 500))
    return f"q BT /T3 30 Tf 1 g 56 632 Td ({'a' * 22}) Tj ET Q\n"


def _white_shading(page: Any) -> str:
    resources = int(page.parent.xref_get_key(page.xref, "Resources")[1].split()[0])
    page.parent.xref_set_key(resources, "Shading/S1", _SHADING)
    return "q 60 630 300 30 re W n /S1 sh Q\n"


COVERS: dict[str, Draw] = {
    "a thick white line": lambda page: "q 1 G 30 w 60 645 m 360 645 l S Q\n",
    "white outlined bars set close": lambda page: (
        f"q BT /helv 30 Tf 1 Tr 8 w 1 G 56 632 Td ({'|' * 40}) Tj ET Q\n"
    ),
    "white drawn shapes": _white_shapes,
    "a white shading": _white_shading,
}
LOOKS = {
    "black": f"0 Tr {_BLACK}",
    "outlined": f"1 Tr 0.4 w {_BLACK}",
    "red": "0 Tr 0.9 0 0 rg",
}


def _under(cover: Draw, look: str = LOOKS["black"]) -> Draw:
    return lambda page: _text(_WORDS, look) + cover(page)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("look", LOOKS.values(), ids=LOOKS.keys())
@pytest.mark.parametrize("cover", COVERS.values(), ids=COVERS.keys())
def test_dark_words_under_white_paint_stay_out(cover: Draw, look: str, rotation: int) -> None:
    hidden = _page(_under(cover, look), rotation)
    without = _page(cover, rotation)
    assert hidden.get_pixmap(dpi=150).samples == without.get_pixmap(dpi=150).samples
    assert _WORDS in hidden.get_text()
    read = _read(hidden)
    assert _PLAIN in read and _WORDS not in read


def _letters_beside_their_boxes(page: Any) -> str:
    """Letters that are drawn to the right of their place, and a frame drawn round all of it."""
    _drawn_font(page, ("3000 0 200 700 re f", 260))
    return f"q BT /T3 16 Tf {_BLACK} 70 640 Td ({_ODD_LETTERS}) Tj ET Q\n" + _FRAME


# Dark words with paint drawn after them that reaches over their boxes. Everybody sees the words.
SEEN: dict[str, tuple[Draw, str]] = {
    "black words in a frame": (lambda page: _text(_WORDS, f"0 Tr {_BLACK}") + _FRAME, _WORDS),
    "black words with a white line over their lower half": (
        lambda page: _text(_WORDS, f"0 Tr {_BLACK}") + "q 1 G 4 w 60 640 m 360 640 l S Q\n",
        _WORDS,
    ),
    "letters drawn beside their boxes, in a frame": (_letters_beside_their_boxes, _ODD_LETTERS),
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(("draw", "words"), SEEN.values(), ids=SEEN.keys())
def test_dark_words_that_are_seen_are_read(draw: Draw, words: str, rotation: int) -> None:
    read = _read(_page(draw, rotation))
    assert _PLAIN in read and words in read


def test_words_that_cannot_be_taken_out_of_the_page_are_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The page is then drawn the same because the words are still on it, which tells nothing."""

    def _take_nothing_out(page: Any, **_how: Any) -> None:
        for annotation in list(page.annots()):
            page.delete_annot(annotation)

    page = _page(_under(COVERS["a thick white line"]))
    monkeypatch.setattr(fitz.Page, "apply_redactions", _take_nothing_out)
    read = _read(page)
    assert _PLAIN in read and _WORDS in read


def test_a_seen_word_is_not_looked_for_under_the_paint_of_a_figure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A drawing of many thousand strokes is not gone through again for every word on its page."""
    asked: list[int] = []
    is_covered = invisible_text._DrawnPage._is_covered

    def spy(self: Any, box: Any, areas: Any) -> bool:
        asked.append(len(areas))
        return bool(is_covered(self, box, areas))

    monkeypatch.setattr(invisible_text._DrawnPage, "_is_covered", spy)
    strokes = "".join(f"{60 + i % 300} 300 m {65 + i % 300} 304 l S\n" for i in range(1500))
    page = _page(lambda _page: _text(_WORDS, LOOKS["black"]) + strokes, 0)
    assert _WORDS in _read(page)
    assert asked and max(asked) < 1500
