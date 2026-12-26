"""A scan that is sent as a typed report is named, so that AEMS can tell the teacher.

A scanner can write its text in a way scan_text_layer does not know. Pictures then fill the pages
while the text in the file goes to AEMS as the answer. The rule is that of AEMS's
pdf/scan_text_layer.py, and so are the pages here.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import pytest

from aems_agent import grading_bundle
from aems_agent.grading_bundle import generate_bundle

# What a scanner read on each sheet: no two sheets say the same.
READ = [
    "Jamvikt i vertikalled ger stodkraften N1 och sedan foljer momentet vid inspanningen",
    "Von Mises sigma blir storre an flytgransen darfor maste godstjockleken okas rejalt",
    "Knacklasten enligt Euler andra fallet kritisk langd elasticitetsmodul troghetsradie",
    "Temperaturen hojs varvid stangen utvidgas men vaggen haller emot och tryck uppstar",
]
Step = Callable[[Any, int], None]


def _picture(number: int) -> Any:
    with fitz.open() as document:
        page = document.new_page(width=595, height=842)
        for row in range(10 + number):
            page.draw_line((80, 100 + 40 * row), (500 - 9 * number, 130 + 40 * row), width=2)
        return page.get_pixmap(dpi=72)


def _sheet(page: Any, number: int) -> None:
    page.insert_image(page.rect, pixmap=_picture(number))


def _with_margins(share: float) -> Step:
    """The picture of the paper is ``share`` of the page, with paper left free around it."""

    def _smaller(page: Any, number: int) -> None:
        side = (1 - share**0.5) / 2
        box = page.rect + (side * 595, side * 842, -side * 595, -side * 842)
        page.insert_image(box, pixmap=_picture(number), keep_proportion=False)

    return _smaller


def _logo(page: Any, number: int) -> None:
    logo = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 40, 12))
    logo.clear_with(90)
    page.insert_image((500, 815, 580, 839), pixmap=logo)


def _background(page: Any, number: int) -> None:
    _sheet(page, 0)


def _large_figure(page: Any, number: int) -> None:
    page.insert_image((5, 40, 590, 780), pixmap=_picture(number), keep_proportion=False)


def _figure(page: Any, number: int) -> None:
    page.insert_image((150, 500, 400, 700), pixmap=_picture(number), keep_proportion=False)


def _clear_text(page: Any, number: int) -> None:
    page.insert_text((60, 300 + 40 * number), READ[number % 4], fill_opacity=0)


def _line_across(page: Any, number: int) -> None:
    page.insert_text((60, 400), READ[number % 4])


def _layer(page: Any, number: int) -> None:
    page.insert_text((60, 300), READ[number % 4], render_mode=3)


def _second_layer(page: Any, number: int) -> None:
    page.insert_text((60, 340), READ[(number + 1) % 4], render_mode=3)


def _white(page: Any, number: int) -> None:
    page.insert_text((60, 300), READ[number % 4], color=(1, 1, 1))


def _labels(page: Any, number: int) -> None:
    """What a student typed on a figure: drawn on it, and other words on each figure."""
    words = READ[number % 4].split()
    for row in range(3):
        page.insert_text((180, 330 + 30 * row), " ".join(words[4 * row : 4 * row + 4]))


def _title(page: Any, number: int) -> None:
    page.insert_text((60, 25), f"Figur {number}. Nat och laster")


def _turned(page: Any, number: int) -> None:
    page.set_rotation(90)


def _stamp(page: Any, number: int) -> None:
    page.insert_text((60, 60), f"Tentamen 2026-01-12  Inskannad av tentamensservice, blad {number}")


def _caption(page: Any, number: int) -> None:
    page.insert_text((60, 25), f"Figur {number}. {READ[number % 4]}")


def _answer(page: Any, number: int) -> None:
    for row in range(8):
        page.insert_text((60, 120 + 20 * row), f"Rad {row}. {READ[(number + row) % 4]}")


def _pdf(path: Path, *pages: list[Step]) -> Path:
    with fitz.open() as document:
        for number, steps in enumerate(pages):
            page = document.new_page(width=595, height=842)
            for step in steps:
                step(page, number)
        document.save(path)
    return path


def _named(source: Path, strategy: str = "smart") -> list[int] | None:
    bundle = generate_bundle(source, strategy=strategy, dpi=36)
    return bundle["metadata"].get("typed_over_pictures")


@pytest.mark.parametrize(
    ("pages", "named"),
    [
        ([[_sheet, _clear_text]] * 4, [1, 2, 3, 4]),
        ([[_sheet, _line_across]] * 4, [1, 2, 3, 4]),
        ([[_sheet, _logo, _clear_text]] * 3, [1, 2, 3]),
        ([[_sheet, _clear_text]], [1]),
        # The backs of the sheets are empty.
        ([[_sheet, _clear_text], [_sheet], [_sheet, _clear_text], [_sheet]], [1, 3]),
        ([[_answer], [_sheet, _clear_text], [_sheet, _clear_text]], [2, 3]),
        # 0.5.7, as AEMS since its release 17: the note also sees a scan with wide margins, and
        # sheets that follow typed pages.
        ([[_with_margins(0.78), _layer]] * 4, [1, 2, 3, 4]),
        ([[_with_margins(0.6), _clear_text]] * 4, [1, 2, 3, 4]),
        ([[_with_margins(0.5), _layer]] * 4, [1, 2, 3, 4]),
        ([[_answer]] * 3 + [[_sheet, _clear_text]] * 2, [4, 5]),
        ([[_answer]] * 3 + [[_with_margins(0.6), _layer]] * 3, [4, 5, 6]),
        ([[_line_across, _with_margins(0.6)]] * 4, [1, 2, 3, 4]),
        ([[_with_margins(0.6), _layer, _turned]] * 4, [1, 2, 3, 4]),
        ([[_with_margins(0.6), _layer, _second_layer, _line_across]] * 4, [1, 2, 3, 4]),
        ([[_answer]] * 3 + [[_sheet, _labels, _title]] * 2, [4, 5]),
    ],
    ids=[
        "clear text",
        "line across",
        "mark of the app",
        "one page",
        "empty backs",
        "typed cover",
        "margins 78 %",
        "margins 60 %",
        "margins 50 %",
        "after typed pages",
        "margins after typed pages",
        "margins, text under the picture",
        "margins, turned",
        "margins, one typed line on the scan",
        "typed on whole sheets",
    ],
)
def test_a_scan_that_is_read_as_typed_is_named(
    tmp_path: Path, pages: list[list[Step]], named: list[int]
) -> None:
    assert _named(_pdf(tmp_path / "scan.pdf", *pages)) == named


@pytest.mark.parametrize(
    "pages",
    [
        [[_answer]] * 3,
        [[_answer, _figure]] * 3,
        [[_large_figure, _caption]] * 4,
        [[_large_figure, _caption]],
        [[_sheet, _line_across], [_large_figure, _caption], [_large_figure, _caption]],
        [[_sheet, _line_across], [_answer], [_answer]],
        [[_background, _answer]] * 4,
        [[_background, _answer, _figure]] * 4,
        [[_answer]] * 3 + [[_with_margins(0.6), _caption]] * 3,
        [[_answer]] * 3 + [[_with_margins(0.6), _line_across]],
        [[_answer]] * 3 + [[_with_margins(0.45), _caption]] * 2,
        # A figure with typed labels on it is no scan (AEMS 1226-SCAN-NOTE-ON-FIGURE-PAGES).
        [[_answer]] * 3 + [[_with_margins(0.45), _labels, _title]] * 2,
        [[_answer]] * 3 + [[_with_margins(0.6), _labels, _title]] * 2,
        [[_answer]] * 3 + [[_with_margins(0.6), _labels, _title, _turned]] * 2,
        [[_with_margins(0.6), _labels]] * 4,
        [[_with_margins(0.6), _layer, _labels, _line_across]] * 4,
    ],
    ids=[
        "typed",
        "figures",
        "large figures",
        "one large figure",
        "cover and large figures",
        "cover",
        "background",
        "background and figures",
        "figures of half a page",
        "one photo with text",
        "smaller figures with a caption that is sent",
        "labels on figures of half a page",
        "labels on larger figures",
        "labels on figures, turned",
        "labels on every figure",
        "more typed than hidden on the figures",
    ],
)
def test_a_typed_report_gets_no_note(tmp_path: Path, pages: list[list[Step]]) -> None:
    assert _named(_pdf(tmp_path / "report.pdf", *pages)) is None


@pytest.mark.parametrize(
    "pages",
    [
        [[_sheet]] * 4,
        [[_sheet, _layer]] * 4,
        [[_sheet, _stamp]] * 4,
        [[_sheet, _layer, _stamp]] * 4,
        [[_sheet, _line_across], [_sheet], [_sheet], [_sheet]],
        # White words over the picture are not sent, so the page goes out as its picture.
        [[_with_margins(0.6), _white]] * 4,
    ],
    ids=["no text", "layer", "stamp", "layer and stamp", "typed on the first sheet", "white"],
)
def test_a_scan_that_is_read_from_its_pictures_gets_no_note(
    tmp_path: Path, pages: list[list[Step]]
) -> None:
    assert _named(_pdf(tmp_path / "scan.pdf", *pages)) is None


def test_the_pages_that_are_sent_are_counted_and_no_others(tmp_path: Path) -> None:
    source = _pdf(tmp_path / "scan.pdf", *[[_sheet, _clear_text]] * 3)
    bundle = generate_bundle(source, strategy="smart", dpi=36, max_pages=2)
    assert bundle["metadata"]["typed_over_pictures"] == [1, 2]


@pytest.mark.parametrize(("strategy", "named"), [("multimodal", None), ("text_only", [1, 2])])
def test_a_scan_sent_without_its_pictures_is_named_too(
    tmp_path: Path, strategy: str, named: list[int] | None
) -> None:
    """In the mode "Pure OCR" the text of the scanner is all that goes to AEMS."""
    source = _pdf(tmp_path / "scan.pdf", *[[_sheet, _layer]] * 2)
    assert _named(source, strategy) == named


def test_a_photo_and_a_file_that_cannot_be_compared_get_no_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    photo = tmp_path / "photo.png"
    _picture(1).save(photo)
    assert _named(photo) is None

    source = _pdf(tmp_path / "scan.pdf", [_sheet, _clear_text])

    def _fails(document: Any, scans: frozenset[int]) -> list[int]:
        raise RuntimeError(READ[0])

    monkeypatch.setattr(grading_bundle, "typed_over_pictures", _fails)
    assert _named(source) is None
    assert "RuntimeError" in caplog.text and READ[0] not in caplog.text
