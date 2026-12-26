"""The pages of AEMS's test of the same name, read by the agent.

Defect class: VISIBLE WHITE WORDS IN HEAVY LETTERS WERE LEFT OUT (1226H-READING-5).

White words are read when most of the boxes of their letters shows another colour: the ground
they stand on. Heavy letters fill their boxes, so less of them than that shows the ground: the
white header of a table in a heavy face with bold, as an office program writes it, was not read.
The ground is now also asked from the page drawn without the words. Other letters in the place of
the words would go with them, so then nothing is told, and the words stay out as before.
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
    _BAR,
    _WHITE,
    Draw,
    _drawn_font,
    _page,
    _text,
)

_HEADER = "aaaa aaa"
# Drawn shapes that fill this much of the width of their letters.
_WEIGHTS = {"three fifths": 300, "seven tenths": 350, "four fifths": 400}
# A row of letters "l" in the plain face, and blocks as wide as their letters with the bar seen between them.
_STEMS = "l" * 24
_BLOCK_OF_A_STEM = ("20 -200 182 1100 re f", 222)


def _in_heavy_letters(width: int) -> Draw:
    """A white header on its bar, in drawn shapes ``width`` thousandths of their size wide."""

    def _draw(page: Any) -> str:
        _drawn_font(page, (f"{(500 - width) // 2} -200 {width} 900 re f", 500))
        return _BAR + f"q BT /T3 12 Tf {_WHITE} 70 640 Td ({_HEADER}) Tj ET Q\n"

    return _draw


HEAVY: dict[str, Draw] = {
    f"a header in heavy letters that fill {share} of their width": _in_heavy_letters(width)
    for share, width in _WEIGHTS.items()
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("draw", HEAVY.values(), ids=HEAVY.keys())
def test_a_white_header_in_heavy_letters_is_read(draw: Draw, rotation: int) -> None:
    read = _read(_page(draw, rotation))
    assert _PLAIN in read and _HEADER in read


def _blocks(page: Any) -> str:
    """A bar and on it a row of white blocks, each as wide as a letter "l", the bar seen between them."""
    _drawn_font(page, _BLOCK_OF_A_STEM)
    return _BAR + f"q BT /T3 12 Tf {_WHITE} 70 640 Td ({'a' * len(_STEMS)}) Tj ET Q\n"


def _stems_on_blocks(page: Any) -> str:
    return _blocks(page) + _text(_STEMS, f"0 Tr {_WHITE}")


def _across_thin_bars(page: Any) -> str:
    """White words across dark bars, painted before them, that fill under half of the place."""
    bars = "".join(f"{60 + 5 * at} 636 2 21 re f\n" for at in range(68))
    return f"q 0.1 0.3 0.7 rg\n{bars}Q\n" + _text(_WORDS, f"0 Tr {_WHITE}")


# White words that are not told from what is drawn at their place, and what must not be read.
NOT_TOLD: dict[str, tuple[Draw, str]] = {
    "white letters on white blocks with the bar seen between the blocks": (
        _stems_on_blocks,
        _STEMS,
    ),
    "white words across thin bars that fill under half of their place": (
        _across_thin_bars,
        _WORDS,
    ),
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_white_letters_on_white_blocks_stay_out(rotation: int) -> None:
    """The blocks would go from the page with the letters, and the bar under them is no ground of the letters."""
    hidden = _page(_stems_on_blocks, rotation)
    without = _page(_blocks, rotation)
    assert hidden.get_pixmap(dpi=150).samples == without.get_pixmap(dpi=150).samples
    assert _STEMS in hidden.get_text()
    read = _read(hidden)
    assert _PLAIN in read and _STEMS not in read


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_white_words_across_thin_bars_stay_out(rotation: int) -> None:
    read = _read(_page(_across_thin_bars, rotation))
    assert _PLAIN in read and _WORDS not in read


@pytest.mark.parametrize("rotation", [0, 90])
def test_letters_that_run_into_one_bar_stay_out(rotation: int) -> None:
    """Blocks wider than their letters: none of them stands out, whatever ground lies under the bar."""
    read = _read(_page(_in_heavy_letters(600), rotation))
    assert _PLAIN in read and _HEADER not in read


def _two_headers(page: Any) -> str:
    """A header in heavy letters, and one in a plain face on a bar of its own."""
    plain = "q 0.1 0.3 0.7 rg 60 536 340 21 re f Q\n" + _text(
        _WORDS, f"0 Tr {_WHITE}", at=(70, 540)
    )
    return _in_heavy_letters(350)(page) + plain


def test_after_too_many_looks_heavy_letters_stay_out_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(invisible_text, "_MAX_LOOKS_WITHOUT", 0, raising=False)
    read = _read(_page(_two_headers))
    assert _PLAIN in read and _WORDS in read and _HEADER not in read


def test_a_page_that_cannot_be_copied_keeps_its_other_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the heavy letters stay out; the page is still looked at for every other text."""

    def _refuse(*_args: Any, **_how: Any) -> None:
        raise RuntimeError("no copy")

    page = _page(_two_headers)
    monkeypatch.setattr(fitz.Document, "insert_pdf", _refuse)
    read = _read(page)
    assert _PLAIN in read and _WORDS in read and _HEADER not in read
