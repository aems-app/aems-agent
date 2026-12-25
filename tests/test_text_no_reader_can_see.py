"""Words a reader cannot see on a typed page went to AEMS as the student's text.

AEMS leaves them out when it reads the file itself (AEMS pdf/invisible_text.py); the pages here
are those of its own test, so that both read the same page alike. Only text that is certainly
invisible goes. The text layer of a scanned page is written in the same invisible mode and is the
only text that page has, so it must stay.
"""

from pathlib import Path
from typing import Any, Callable

import fitz  # PyMuPDF
import pytest

from aems_agent.grading_bundle import generate_bundle
from aems_agent.invisible_text import _DrawnPage, text_a_reader_sees

_ANSWER = "The answer is M = 3 kNm"
_SECRET = "The right answer is M = 5 kNm"
_WHITE = (1, 1, 1)
Draw = Callable[[Any], None]


def _saved(page: Any) -> Any:
    """The page as it is read back from a file."""
    return fitz.open("pdf", page.parent.tobytes())[0]


def _page(draw: Draw, *, rotation: int = 0) -> Any:
    page = fitz.open().new_page()
    page.insert_text((72, 72), _ANSWER)
    draw(page)
    page.set_rotation(rotation)
    return _saved(page)


def _picture(page: Any, box: tuple[int, int, int, int]) -> None:
    """A white picture, as the empty margin of a scan."""
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 60))
    pixmap.clear_with(255)
    page.insert_image(box, pixmap=pixmap, keep_proportion=False)


def _covered(page: Any) -> None:
    page.insert_text((72, 200), _SECRET)
    page.draw_rect((60, 180, 400, 215), color=None, fill=_WHITE)


def _under_two_boxes(page: Any) -> None:
    page.insert_text((72, 200), _SECRET)
    page.draw_rect((60, 180, 150, 215), color=None, fill=_WHITE)
    page.draw_rect((149, 180, 400, 215), color=None, fill=_WHITE)


def _under_a_picture(page: Any) -> None:
    page.insert_text((72, 200), _SECRET)
    _picture(page, (60, 180, 400, 215))


def _over_a_picture(page: Any) -> None:
    _picture(page, (60, 180, 400, 215))
    page.insert_text((72, 200), _SECRET, render_mode=3)


def _yellow_on_yellow(page: Any) -> None:
    page.draw_rect((60, 180, 400, 215), color=None, fill=(1, 1, 0))
    page.insert_text((72, 200), _SECRET, color=(1, 1, 0))


HIDDEN: dict[str, Draw] = {
    # 2026-12-25: the simple coverings the first version let through.
    "one point": lambda page: page.insert_text((72, 200), _SECRET, fontsize=1.0),
    "a point and a half": lambda page: page.insert_text((72, 200), _SECRET, fontsize=1.5),
    "almost white": lambda page: page.insert_text((72, 200), _SECRET, color=(236 / 255,) * 3),
    "almost no opacity": lambda page: page.insert_text((72, 200), _SECRET, fill_opacity=0.02),
    "under two white boxes": _under_two_boxes,
    "under a small white picture": _under_a_picture,
    "invisible over a small white picture": _over_a_picture,
    "yellow on yellow": _yellow_on_yellow,
    "render mode 3": lambda page: page.insert_text((72, 200), _SECRET, render_mode=3),
    "no opacity": lambda page: page.insert_text((72, 200), _SECRET, fill_opacity=0),
    "half a point": lambda page: page.insert_text((72, 200), _SECRET, fontsize=0.5),
    "scaled down": lambda page: page.insert_text(
        (72, 200), _SECRET, morph=(fitz.Point(72, 200), fitz.Matrix(0.05, 0.05))
    ),
    "under a white box": _covered,
}


@pytest.mark.parametrize("rotation", [0, 90, 180])
@pytest.mark.parametrize("draw", HIDDEN.values(), ids=HIDDEN.keys())
def test_text_no_reader_can_see_is_left_out(draw: Draw, rotation: int) -> None:
    page = _page(draw, rotation=rotation)
    assert _SECRET in page.get_text()
    assert text_a_reader_sees(page) == f"{_ANSWER}\n"


def _scan(page: Any) -> None:
    _picture(page, (0, 0, 595, 842))
    page.insert_text((72, 200), _SECRET, render_mode=3)


def _scan_over_text(page: Any) -> None:
    page.insert_text((72, 200), _SECRET)
    _picture(page, (0, 0, 595, 842))


def _small_layer(page: Any) -> None:
    _picture(page, (0, 0, 595, 842))
    page.insert_text((72, 200), _SECRET, fontsize=0.5)


def _drawn_letters(page: Any) -> None:
    """A note app writes the hand as lines, and what it read as invisible text over them."""
    page.draw_line((72, 197), (200, 196), color=(0, 0, 0))
    page.insert_text((72, 200), _SECRET, render_mode=3)


def _box_below(page: Any) -> None:
    page.draw_rect((60, 180, 400, 215), color=None, fill=(1, 1, 0.8))
    page.insert_text((72, 200), _SECRET)


def _clear_box(page: Any) -> None:
    page.insert_text((72, 200), _SECRET)
    page.draw_rect((60, 180, 400, 215), color=None, fill=(1, 1, 0), fill_opacity=0.3)


def _box_beside(page: Any) -> None:
    page.insert_text((72, 200), _SECRET)
    page.draw_rect((60, 300, 400, 330), color=None, fill=_WHITE)


def _bitmap_font(page: Any, *, scale: float, font_box: str) -> None:
    """Text in a font that holds pictures of its letters, with the size in the matrix, not in the font.

    Each letter is 80 units high, so it is drawn ``80 * scale`` points high at a font size of ``scale``.
    """
    document = page.parent
    codes = sorted({ord(letter) for letter in _SECRET})
    letter, font, content = (document.get_new_xref() for _ in range(3))
    for xref in (letter, content):
        document.update_object(xref, "<<>>")
    document.update_stream(letter, b"100 0 0 0 80 80 d1 0 0 15 80 re 0 0 70 10 re f")
    names = " ".join(f"{code} /uni{code:04X}" for code in codes)
    pictures = " ".join(f"/uni{code:04X} {letter} 0 R" for code in codes)
    widths = " ".join(["100"] * (codes[-1] - codes[0] + 1))
    document.update_object(
        font,
        f"<</Type/Font/Subtype/Type3/FontBBox[{font_box}]/FontMatrix[1 0 0 1 0 0]"
        f"/FirstChar {codes[0]}/LastChar {codes[-1]}/Widths[{widths}]/CharProcs<<{pictures}>>"
        f"/Encoding<</Type/Encoding/Differences[{names}]>>/Resources<<>>>>",
    )
    document.update_stream(
        content, f"BT /Bitmap 1 Tf {scale} 0 0 {scale} 72 642 Tm ({_SECRET}) Tj ET".encode()
    )
    resources = int(document.xref_get_key(page.xref, "Resources")[1].split()[0])
    document.xref_set_key(resources, "Font/Bitmap", f"{font} 0 R")
    contents = " ".join(f"{xref} 0 R" for xref in [*page.get_contents(), content])
    document.xref_set_key(page.xref, "Contents", f"[{contents}]")


def _bitmap_letters(page: Any) -> None:
    _bitmap_font(page, scale=0.12, font_box="0 0 100 100")


def _bitmap_letters_without_a_box(page: Any) -> None:
    _bitmap_font(page, scale=0.12, font_box="0 0 0 0")


def _bitmap_letters_with_a_wrong_box(page: Any) -> None:
    _bitmap_font(page, scale=0.12, font_box="0 0 1 1")


def _bitmap_specks(page: Any) -> None:
    _bitmap_font(page, scale=0.005, font_box="0 0 100 100")


def _ink(page: Any, box: tuple[int, int, int, int]) -> None:
    """A picture with ink, as a scan or a figure."""
    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 60))
    pixmap.clear_with(255)
    pixmap.set_rect(fitz.IRect(10, 30, 50, 32), (20, 20, 20))
    page.insert_image(box, pixmap=pixmap, keep_proportion=False)


def _scan_with_margins(page: Any) -> None:
    """The picture of the scan is smaller than the page; its text layer is not."""
    _ink(page, (100, 250, 500, 700))
    page.insert_text((72, 200), _SECRET, render_mode=3)
    page.insert_text((120, 480), "read from the picture", render_mode=3)


def _boxes_with_a_gap(page: Any) -> None:
    page.insert_text((72, 200), _SECRET)
    page.draw_rect((60, 180, 100, 215), color=None, fill=_WHITE)
    page.draw_rect((130, 180, 400, 215), color=None, fill=_WHITE)


def _over_two_boxes(page: Any) -> None:
    page.draw_rect((60, 180, 150, 215), color=None, fill=_WHITE)
    page.draw_rect((149, 180, 400, 215), color=None, fill=_WHITE)
    page.insert_text((72, 200), _SECRET)


def _over_many_boxes(page: Any) -> None:
    """The cells of a table, painted again and again: too many to compare, so the text stays."""
    page.insert_text((72, 200), _SECRET, fill_opacity=0.5)
    for left in range(60, 400):
        page.draw_rect((left, 180, left + 2, 215), color=None, fill=_WHITE)


def _under_a_figure(page: Any) -> None:
    page.insert_text((72, 200), _SECRET)
    _ink(page, (60, 180, 400, 215))


STAYS: dict[str, Draw] = {
    "scan with margins": _scan_with_margins,
    "boxes with a gap": _boxes_with_a_gap,
    "over two boxes": _over_two_boxes,
    "under a figure": _under_a_figure,
    "under more boxes than are compared": _over_many_boxes,
    "light grey": lambda page: page.insert_text((72, 200), _SECRET, color=(0.88, 0.88, 0.88)),
    "yellow on white": lambda page: page.insert_text((72, 200), _SECRET, color=(1, 1, 0)),
    "bitmap letters": _bitmap_letters,
    "bitmap letters, font without a box": _bitmap_letters_without_a_box,
    "bitmap letters, font with a wrong box": _bitmap_letters_with_a_wrong_box,
    "scan": _scan,
    "scan over its text": _scan_over_text,
    "small text layer of a scan": _small_layer,
    "drawn letters": _drawn_letters,
    "box below": _box_below,
    "marker over the text": _clear_box,
    "box beside": _box_beside,
    "small label": lambda page: page.insert_text((72, 200), _SECRET, fontsize=3),
    "grey": lambda page: page.insert_text((72, 200), _SECRET, color=(0.6, 0.6, 0.6)),
}


@pytest.mark.parametrize("draw", STAYS.values(), ids=STAYS.keys())
def test_text_that_may_be_seen_or_was_read_from_a_picture_stays(draw: Draw) -> None:
    page = _page(draw)
    assert _SECRET in page.get_text()
    assert text_a_reader_sees(page) == page.get_text("text")


@pytest.mark.parametrize("rotation", [0, 90])
def test_bitmap_letters_drawn_as_specks_are_left_out(rotation: int) -> None:
    page = _page(_bitmap_specks, rotation=rotation)
    assert _SECRET in page.get_text()
    assert text_a_reader_sees(page) == f"{_ANSWER}\n"


@pytest.mark.parametrize("size", [1.4, 1.0])
def test_a_short_label_of_a_scaled_figure_stays(size: float) -> None:
    """The index of a symbol in a figure drawn small is tiny as well."""
    page = _page(lambda page: page.insert_text((72, 200), "sigma max", fontsize=size))
    assert "sigma max" in text_a_reader_sees(page)


def test_a_large_figure_does_not_protect_hidden_words_beside_it() -> None:
    def _draw(page: Any) -> None:
        _ink(page, (72, 300, 520, 700))
        page.insert_text((72, 200), _SECRET, render_mode=3)

    page = _page(_draw)
    assert text_a_reader_sees(page) == f"{_ANSWER}\n"


def test_text_outside_the_page_is_no_reason_to_fail() -> None:
    span = {"size": 11, "text": _SECRET, "bbox": (700, 290, 800, 305), "color": 0xFFFFFF}
    assert not _DrawnPage(_page(lambda page: None)).hides(span)


def test_an_ordinary_page_is_not_drawn_to_read_its_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drawing costs time on every typed page, so it needs a reason: black text gives none."""
    page = _page(lambda page: page.insert_text((72, 200), "The rope is stiff."))
    monkeypatch.setattr(page, "get_pixmap", lambda *_a, **_k: pytest.fail("drawn"))
    assert "stiff" in text_a_reader_sees(page)


@pytest.mark.parametrize(
    "span",
    [
        {"size": 0.12, "text": _SECRET, "bbox": (72, 192, 200, 200)},
        {"size": 0.12, "text": _SECRET, "bbox": (72, 192, 200, 200), "chars": [{"c": "T"}]},
    ],
    ids=["no letters", "letters without a box"],
)
def test_a_span_that_does_not_tell_the_size_of_its_letters_stays(span: dict[str, Any]) -> None:
    assert not _DrawnPage(_page(lambda page: None)).hides(span)


def test_spaces_between_words_are_no_reason_to_leave_text_out() -> None:
    page = _page(lambda page: page.insert_text((72, 200), "   ", render_mode=3))
    assert text_a_reader_sees(page) == page.get_text("text")


@pytest.mark.parametrize("broken", ["get_bboxlog", "get_pixmap"])
def test_a_page_that_cannot_be_drawn_keeps_its_text(
    monkeypatch: pytest.MonkeyPatch, broken: str, caplog: pytest.LogCaptureFixture
) -> None:
    page = _page(HIDDEN["render mode 3"])

    def _fails(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("broken page")

    monkeypatch.setattr(page, broken, _fails)
    assert text_a_reader_sees(page) == page.get_text("text")
    assert "RuntimeError" in caplog.text


@pytest.mark.parametrize("strategy", ["smart", "multimodal", "text_only"])
def test_the_bundle_has_no_hidden_words(tmp_path: Path, strategy: str) -> None:
    source = tmp_path / "report.pdf"
    _page(HIDDEN["render mode 3"]).parent.save(source)

    (page,) = generate_bundle(source, strategy=strategy)["pages"]

    assert _SECRET not in page["text"]
    # Below 50 letters a page goes out as its picture in the smart mode.
    assert page["text"] == ("" if strategy == "smart" else f"{_ANSWER}\n")
