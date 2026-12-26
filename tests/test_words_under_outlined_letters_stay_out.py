"""The pages of AEMS's test of the same name, read by the agent.

Defect class: WORDS NOBODY CAN SEE REACHED THE MODEL UNDER LETTERS DRAWN AS AN OUTLINE (1226G-READING-1).

White words on white paper, and over them one row of a dark letter drawn with a thick outline: the
page shows dark blocks with thin gaps. An outline paints outside the box of its letter, and the
drawing order lists it as text, which was never counted as paint. So the blocks passed for a
coloured ground and the gaps for the white letters. The same row can be a font of drawn shapes
(Type 3), which is what a browser writes for ``-webkit-text-stroke``.

Defect class: VISIBLE WHITE WORDS WERE LOST BESIDE A LINE IN BOLD MADE WITH AN OUTLINE (found in this round).

MuPDF gives an outline ten line widths of room for its sharp corners, and the first repair took all
of that room for ink. A white table header was then lost when a line in such bold stood close above
or below it and was written after it.

Defect class: VISIBLE WHITE WORDS WERE LOST BESIDE A LINE IN BOLD MADE WITH AN OUTLINE OF ONE POINT OR A HAIRLINE (review of this round).

The second repair gave the room to every outline whose drawn box is larger than its letters by
three quarters of their size. An outline of one point, the width a PDF has when it sets none, and
a hairline (width 0) both get a box ten points larger, which is more than that at every usual size
of type: the header of a table was lost above a row in such bold. The ink of an outline lies half a
line width beside its letter, a twentieth of the room, and only that counts. So the header is also
read near a row of blocks, which took it out up to 50 points away.

Defect class: BLACK WORDS DRAWN AS AN OUTLINE WERE READ UNDER THE BOX THAT COVERS THEM (1226G-READING-4).

Whether a text lies under a box was asked from the place of its filled letters in the drawing
order. Words that are only an outline had no such place and counted as drawn after every box.

Defect class: WORDS NOBODY CAN SEE REACHED THE MODEL UNDER DRAWN SHAPES WHOSE FONT HAS A SUBSET TAG (1226H-READING-1).

A font of drawn shapes was known by the name it gives itself. A program for charts writes that
name with a subset tag, six characters and a plus sign, and the drawing order gives the name
without it. So a row of blocks in such a font was no paint, and the white words under it were read.
The name without its tag is also that of every ordinary font of the same family on the page, and
the numbers of a dense chart are drawn shapes that run into each other. Letters known by that name
only therefore count as paint where the drawn page shows none of the ink under them.
"""

from collections.abc import Callable
from typing import Any

import fitz  # PyMuPDF
import pytest

from tests.test_typed_page_read_as_the_server import (
    _PLAIN,
    _WORDS,
    _read,
)

# In the colours of a content stream: fill, then outline.
_WHITE, _DARK, _BLACK = "1 1 1 rg 1 1 1 RG", "0.1 0.2 0.6 rg 0.1 0.2 0.6 RG", "0 g 0 G"
# A grey that everybody tells from paper.
_PALE = "0.8 g 0.8 G"
_BAR = "q 0.1 0.3 0.7 rg 60 636 340 21 re f Q\n"
_TALL_BAR = "q 0.1 0.3 0.7 rg 60 600 340 80 re f Q\n"
# Letters that reach under their line: the outline of these reaches furthest down.
_BOLD = "Tryckspanning og jamvikt pq y"
# A drawn shape, and the width its letter takes. This one is wider than that, as an outlined bar is.
_BLOCK = ("-40 -350 340 1250 re f", 260)
# One that lies wholly under the line its letter stands on.
_BLOCK_BELOW = ("-40 -1600 340 1250 re f", 260)
# One that stays inside its width.
_SMALL_SHAPE = ("175 0 150 700 re f", 500)
# One that hangs over to the left of its letter, as a mark before a heading does.
_MARK = ("-500 0 600 700 re f", 260)
# A row of a table, and the cells of its header.
_SUM = "Summa 12,5 kN och 14,0 MPa"
_CELLS = ("Last [kN]", "Moment [kNm]", "Resultat")
# Bold as programs for reports make it. One point is the width of a PDF that sets none; 0 is a hairline.
_BOLD_LOOKS = {
    "bold made with an outline of one point": "2 Tr 1 w",
    "bold made with a hairline": "2 Tr 0 w",
    "an outline of one point": "1 Tr 1 w",
    "a hairline": "1 Tr 0 w",
}
Draw = Callable[[Any], str]


def _text(words: str, look: str, size: float = 12, at: tuple[float, float] = (70, 640)) -> str:
    """``words`` in a content stream; ``look`` sets colour, outline and the way of drawing."""
    return f"q BT /helv {size} Tf {look} {at[0]} {at[1]} Td ({words}) Tj ET Q\n"


def _hidden() -> str:
    return _text(_WORDS, f"0 Tr {_WHITE}")


def _row(
    mode: int, glyph: str = "|", state: str = "", scale: float = 1.0, base: float = 639
) -> str:
    """A row of one dark letter with an outline of 4.5 points, 2 points between the letters."""
    size, spacing, outline, left, base = (number / scale for number in (16, 2.0, 4.5, 62, base))
    count = int(200 / (16 * 0.27 + 2.0)) + 1
    look = f"{mode} Tr {outline} w {_DARK} {spacing} Tc"
    turn = f"{scale} 0 0 {scale} 0 0 cm " if scale != 1 else ""
    return f"q {turn}{state}BT /helv {size} Tf {look} {left} {base} Td ({glyph * count}) Tj ET Q\n"


def _drawn_font(page: Any, shape: tuple[str, int], names: str = "", is_apart: bool = True) -> None:
    """Gives the page the font /T3 whose letter ``a`` is ``shape``: a font of drawn shapes.

    ``names`` are the names the font gives itself. A font is an object apart, or it is written
    into the list of fonts of the page.
    """
    document = page.parent
    drawing = document.get_new_xref()
    document.update_object(drawing, "<<>>")
    document.update_stream(drawing, f"{shape[1]} 0 0 0 0 0 d1 {shape[0]}".encode("latin-1"))
    font = (
        f"<< /Type /Font /Subtype /Type3 {names} /FontBBox [0 0 0 0] "
        f"/FontMatrix [0.001 0 0 0.001 0 0] /CharProcs << /a {drawing} 0 R >> /Resources << >> "
        "/FirstChar 97 /LastChar 97 /Encoding << /Type /Encoding /Differences [97 /a] >> "
        f"/Widths [{shape[1]}] >>"
    )
    if is_apart:
        apart = document.get_new_xref()
        document.update_object(apart, font)
        font = f"{apart} 0 R"
    resources = int(document.xref_get_key(page.xref, "Resources")[1].split()[0])
    document.xref_set_key(resources, "Font/T3", font)


def _shapes(
    names: str = "",
    is_apart: bool = True,
    shape: tuple[str, int] = _BLOCK,
    base: float = 639,
) -> Draw:
    """A row of drawn shapes, each wider than its letter, 2 points between the letters."""

    def _draw(page: Any) -> str:
        _drawn_font(page, shape, names, is_apart)
        return f"q BT /T3 16 Tf {_DARK} 2 Tc 62 {base} Td ({'a' * 32}) Tj ET Q\n"

    return _draw


def _page(draw: Draw, rotation: int = 0) -> Any:
    """A page with one plain line and what ``draw`` writes into its content stream."""
    document = fitz.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 72), _PLAIN)
    stream = draw(page)
    document.update_stream(page.get_contents()[0], page.read_contents() + stream.encode("latin-1"))
    page.set_rotation(rotation)
    return fitz.open("pdf", document.tobytes())[0]


# What is drawn over the white words, after them. Nobody sees the words.
ROWS: dict[str, Draw] = {
    "outlined bars": lambda page: _row(1),
    "filled and outlined bars": lambda page: _row(2),
    "outlined letters": lambda page: _row(1, "I"),
    "outlined bars with round corners": lambda page: _row(1, state="1 j "),
    "outlined bars with cut corners": lambda page: _row(1, state="1 M "),
    "outlined bars drawn at half the size and enlarged": lambda page: _row(1, scale=2.0),
    "white bars with a dark outline": lambda page: _row(2).replace(
        _DARK, "1 1 1 rg 0.1 0.2 0.6 RG"
    ),
    "drawn shapes": _shapes(),
    "drawn shapes below the line of their letters": _shapes(shape=_BLOCK_BELOW, base=658),
    "drawn shapes in a font with a name": _shapes("/Name /Arial"),
    "drawn shapes in a font with two names": _shapes("/Name /Arial /BaseFont /Helvetica"),
    "drawn shapes in a font with a long name": _shapes(f"/Name /{'Avenir' * 9}"),
    "drawn shapes in a font written into the page": _shapes("/Name /Arial", is_apart=False),
    "drawn shapes in a font without a name written into the page": _shapes(is_apart=False),
    "drawn shapes in a font with a subset tag": _shapes("/Name /ABCDEF+Arial"),
    "drawn shapes in a font named as a program for charts names it": _shapes(
        "/Name /OHMIUF+DejaVuSans /BaseFont /OHMIUF+DejaVuSans"
    ),
    "drawn shapes in a font with a tag of small letters and digits": _shapes("/Name /ab12cd+Arial"),
    "drawn shapes in a font with a tag and a long name": _shapes(f"/Name /ABCDEF+{'Avenir' * 9}"),
    "drawn shapes in a font with a tag and nothing after it": _shapes("/Name /ABCDEF+"),
    "drawn shapes in a font with a tag written into the page": _shapes(
        "/Name /ABCDEF+Arial", is_apart=False
    ),
    "drawn shapes below the line of their letters in a font with a subset tag": _shapes(
        "/Name /ABCDEF+Arial", shape=_BLOCK_BELOW, base=658
    ),
    "pale drawn shapes in a font with a subset tag": lambda page: _shapes("/Name /ABCDEF+Arial")(
        page
    ).replace(_DARK, _PALE),
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("row", ROWS.values(), ids=ROWS.keys())
def test_white_words_under_a_row_of_outlined_letters_stay_out(row: Draw, rotation: int) -> None:
    hidden = _page(lambda page: _hidden() + row(page), rotation)
    without = _page(row, rotation)
    assert hidden.get_pixmap(dpi=150).samples == without.get_pixmap(dpi=150).samples
    assert _WORDS in hidden.get_text()
    read = _read(hidden)
    assert _PLAIN in read and _WORDS not in read


def _word_by_word(look: str) -> str:
    """The words, each written apart."""
    return "".join(
        _text(
            word,
            look,
            at=(70 + fitz.get_text_length(_WORDS[: _WORDS.index(word)], "helv", 12), 640),
        )
        for word in _WORDS.split()
    )


def _thick_bars_above(page: Any) -> str:
    """A row of bars whose letters stand above the words; only their outline of 8 points lies on them."""
    return f"q BT /helv 16 Tf 1 Tr 8 w {_DARK} 6 Tc 62 650 Td ({'|' * 30}) Tj ET Q\n"


def _small_words_under_thick_bars(page: Any) -> str:
    return _text(_WORDS, f"0 Tr {_WHITE}", size=8, at=(70, 641)) + _thick_bars_above(page)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_small_white_words_under_the_outline_of_a_row_above_them_stay_out(rotation: int) -> None:
    hidden = _page(_small_words_under_thick_bars, rotation)
    without = _page(_thick_bars_above, rotation)
    assert hidden.get_pixmap(dpi=150).samples == without.get_pixmap(dpi=150).samples
    read = _read(hidden)
    assert _PLAIN in read and _WORDS not in read


def _small_table(size: float, look: str, pitch: float = 1.6) -> Draw:
    """A white header on its bar and a row in ``look`` under it, ``pitch`` sizes from line to line."""
    return lambda page: (
        _BAR
        + _text(_WORDS, f"0 Tr {_WHITE}", size=size)
        + _text(_SUM, f"{look} {_BLACK}", size=size, at=(70, 640 - pitch * size))
    )


def _table_by_cells(size: float) -> Draw:
    """A table written cell by cell: white header cells on a bar, a row in bold, a plain row."""
    row = 1.6 * size
    cells = [
        _text(cell, look, size=size, at=(76 + 120 * column, 700 - row * line + 0.32 * row))
        for line, (look, words) in enumerate(
            [
                (f"0 Tr {_WHITE}", _CELLS),
                (f"2 Tr 1 w {_BLACK}", ("12,5", "30,1", "godkand")),
                (f"0 Tr {_BLACK}", ("14,0", "33,7", "ej godkand")),
            ]
        )
        for column, cell in enumerate(words)
    ]
    return lambda page: f"q 0.1 0.25 0.5 rg 70 700 360 {row} re f Q\n" + "".join(cells)


def _in_shapes(page: Any) -> str:
    """A header in a font of drawn shapes, and a dark row in the same font close under it."""
    _drawn_font(page, _SMALL_SHAPE)
    header = f"q BT /T3 12 Tf {_WHITE} 70 640 Td (aaaa aaa) Tj ET Q\n"
    return _BAR + header + f"q BT /T3 12 Tf {_DARK} 70 624 Td (aaaaaaaaaaaa) Tj ET Q\n"


# Outlines beside white words that everybody sees.
SEEN_WITH_OUTLINES: dict[str, Draw] = {
    "a header with a thin dark outline of its own": lambda page: (
        _BAR + _text(_WORDS, "2 Tr 0.3 w 1 1 1 rg 0.05 0.1 0.3 RG")
    ),
    "a bold header made with an outline": lambda page: _BAR
    + _text(_WORDS, f"2 Tr 0.36 w {_WHITE}"),
    "a bold header made with an outline, written word by word": lambda page: (
        _BAR + _word_by_word(f"2 Tr 0.36 w {_WHITE}")
    ),
    "a heavy header made with a thick outline, written word by word": lambda page: (
        _BAR + _word_by_word(f"2 Tr 1 w {_WHITE}")
    ),
    "a header above a row in bold made with an outline": lambda page: (
        _BAR
        + _text(_WORDS, f"0 Tr {_WHITE}")
        + _text("Summa av alla laster 12", f"2 Tr 0.36 w {_BLACK}", at=(70, 626))
    ),
    "a header before words in bold made with an outline": lambda page: (
        _BAR
        + _text(_WORDS, f"0 Tr {_WHITE}")
        + _text(
            "och sedan",
            f"2 Tr 0.36 w {_BLACK}",
            at=(75 + fitz.get_text_length(_WORDS, "helv", 12), 640),
        )
    ),
    "a header under a later line in bold made with an outline": lambda page: (
        _TALL_BAR
        + _text(_WORDS, f"0 Tr {_WHITE}")
        + _text(_BOLD, f"2 Tr 0.36 w {_BLACK}", at=(70, 653))
    ),
    "a header above a later line in heavy bold made with an outline": lambda page: (
        _TALL_BAR
        + _text(_WORDS, f"0 Tr {_WHITE}")
        + _text(_BOLD, f"2 Tr 0.5 w {_BLACK}", at=(70, 627))
    ),
    "a header on a page with a row of outlined bars": lambda page: (
        _BAR + _text(_WORDS, f"0 Tr {_WHITE}") + _row(1, base=560)
    ),
    "a header 30 points above a row of outlined bars": lambda page: (
        _BAR + _text(_WORDS, f"0 Tr {_WHITE}") + _row(1, base=609)
    ),
    "a header 40 points under a row of outlined bars": lambda page: (
        _BAR + _text(_WORDS, f"0 Tr {_WHITE}") + _row(1, base=679)
    ),
    **{
        f"a header of {size} points above a row in {name}": _small_table(size, look)
        for size in (8, 9, 10)
        for name, look in _BOLD_LOOKS.items()
    },
    "a header of 7 points close above a row in bold made with an outline of one point": (
        _small_table(7, "2 Tr 1 w", pitch=1.3)
    ),
    "a header of 12 points close above a row in bold made with a hairline": (
        _small_table(12, "2 Tr 0 w", pitch=1.25)
    ),
}
# Tables whose row in bold is made with an outline of one point, by the size of their type.
TABLES: dict[str, Draw] = {
    f"a table of {size} points written cell by cell": _table_by_cells(size) for size in (9, 10, 11)
}


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("draw", SEEN_WITH_OUTLINES.values(), ids=SEEN_WITH_OUTLINES.keys())
def test_white_words_with_outlines_beside_them_are_read(draw: Draw, rotation: int) -> None:
    assert _WORDS in _read(_page(draw, rotation))


def _after_a_mark(page: Any) -> str:
    """A header and, written after it, two drawn shapes before it that hang over to the other side.

    The drawn box of the shapes is 7 points larger than their letters on the left only. The room
    is given on both sides, so with it the letters would reach the header on their right.
    """
    _drawn_font(page, _MARK)
    mark = f"q BT /T3 12 Tf {_DARK} 60.5 640 Td (aa) Tj ET Q\n"
    return _BAR + _text(_WORDS, f"0 Tr {_WHITE}") + mark


@pytest.mark.parametrize("rotation", [0, 90])
def test_a_header_is_read_after_drawn_shapes_that_hang_over_to_the_other_side(
    rotation: int,
) -> None:
    assert _WORDS in _read(_page(_after_a_mark, rotation))


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("draw", TABLES.values(), ids=TABLES.keys())
def test_the_header_cells_of_a_table_are_read_above_a_row_in_bold(
    draw: Draw, rotation: int
) -> None:
    read = _read(_page(draw, rotation))
    assert [cell for cell in _CELLS if cell not in read] == []


@pytest.mark.parametrize("rotation", [0, 90])
def test_a_header_in_drawn_shapes_is_read_above_a_row_of_them(rotation: int) -> None:
    assert "aaaa aaa" in _read(_page(_in_shapes, rotation))


_TAGGED = "/Name /OHMIUF+DejaVuSans"
_SHAPES = "aaaaaaa"


def _shapes_that_run_into_each_other(names: str, start: float = 107.5) -> Draw:
    """White drawn shapes on a bar and, written after them, dark ones that begin on the last white one.

    The numbers of a dense chart stand so. Each shape stays inside the box of its letter. The
    middle half of the last white letter ends at 110.5 points.
    """

    def _draw(page: Any) -> str:
        _drawn_font(page, _SMALL_SHAPE, names)
        white = f"q BT /T3 12 Tf {_WHITE} 70 640 Td ({_SHAPES}) Tj ET Q\n"
        return _BAR + white + f"q BT /T3 12 Tf {_BLACK} {start} 640 Td (aa) Tj ET Q\n"

    return _draw


# White drawn shapes that everybody sees, beside later ones of a font with a subset tag.
SEEN_WITH_A_TAGGED_FONT: dict[str, Draw] = {
    "white drawn shapes that later ones of a font with a subset tag run into": (
        _shapes_that_run_into_each_other(_TAGGED)
    ),
    "white drawn shapes that later ones of such a font reach by less than a pixel": (
        _shapes_that_run_into_each_other(_TAGGED, start=110.3)
    ),
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "draw", SEEN_WITH_A_TAGGED_FONT.values(), ids=SEEN_WITH_A_TAGGED_FONT.keys()
)
def test_white_drawn_shapes_are_read_when_later_ones_of_a_tagged_font_run_into_them(
    draw: Draw, rotation: int
) -> None:
    assert _SHAPES in _read(_page(draw, rotation))


_COVER = "q 1 g 60 630 300 30 re f Q\n"
# How the black words are drawn: filled, as an outline, or both.
COVERED: dict[str, Draw] = {
    "filled": lambda page: _text(_WORDS, f"0 Tr {_BLACK}") + _COVER,
    "outline only": lambda page: _text(_WORDS, f"1 Tr 0.4 w {_BLACK}") + _COVER,
    "filled and outlined": lambda page: _text(_WORDS, f"2 Tr 0.4 w {_BLACK}") + _COVER,
}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("draw", COVERED.values(), ids=COVERED.keys())
def test_black_words_under_a_white_box_stay_out(draw: Draw, rotation: int) -> None:
    hidden = _page(draw, rotation)
    without = _page(lambda page: _COVER, rotation)
    assert hidden.get_pixmap(dpi=150).samples == without.get_pixmap(dpi=150).samples
    assert _WORDS in hidden.get_text()
    read = _read(hidden)
    assert _PLAIN in read and _WORDS not in read


# Outlined words that everybody sees.
OUTLINED: dict[str, Draw] = {
    "on paper": lambda page: _text(_WORDS, f"1 Tr 0.4 w {_BLACK}"),
    "on a box painted before them": lambda page: _COVER + _text(_WORDS, f"1 Tr 0.4 w {_BLACK}"),
    "half under a box": lambda page: (
        _text(_WORDS, f"1 Tr 0.4 w {_BLACK}") + "q 1 g 60 630 60 30 re f Q\n"
    ),
}


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("draw", OUTLINED.values(), ids=OUTLINED.keys())
def test_outlined_words_that_are_seen_are_read(draw: Draw, rotation: int) -> None:
    assert _WORDS in _read(_page(draw, rotation))
