"""A page that goes out with its picture names every word on it, also those left out of its text.

AEMS compares the mask over a name on the picture of a page with the text sent for the page. The
agent leaves out of that text what AEMS does not grade, and a white heading on a photo is among it
though everybody reads it on the picture. With such a heading "Namn: ..." the check no longer knew
that a name was there, and the page went to the model with the name in view (AEMS 1226F-READING-9).
The page now carries every word under ``all_text`` when some were left out.

Without its picture a sheet has only what the scanner read on it (AEMS 1226F-READING-10): in the
mode that sends text alone, a scan with white scanner text went out empty and without a note.

A typed page with few words goes out in the mode "smart" with its picture and without its text,
which the grading reads from the picture. The words were then compared with the text before it
was cleared, so none were named, and the check had nothing to read: a short cover "Namn: ..."
went on when AEMS did not read the label on the picture (AEMS 1226H-NAMES-2).
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import pytest

from aems_agent import grading_bundle
from aems_agent.grading_bundle import generate_bundle, get_cache_key

# The official test person of the Swedish tax agency.
_NAME = "Namn och personnummer: 20121212-1212"
_BODY = "Normalspanningen i stangen foljer av kraften och tvarsnittets area. "
_READ_BY_A_SCANNER = "Uppgift svar sigma F A MPa enligt figur"
_WHITE = (1, 1, 1)
Draw = Callable[[Any], None]


def _drawing(width: int, height: int, ground: int = 255) -> Any:
    pixmap = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, width, height))
    pixmap.clear_with(ground)
    for row in range(10, height - 4, 23):
        pixmap.set_rect(fitz.IRect(12, row, width - 30 - row % 50, row + 3), (120,))
    return pixmap


def _pdf(path: Path, *pages: Draw) -> Path:
    with fitz.open() as document:
        for draw in pages:
            draw(document.new_page(width=595, height=842))
        document.save(path)
    return path


def _name_on_a_photo(page: Any) -> None:
    """A dark photo across the top with the name in white on it, and a typed answer below."""
    page.insert_image((30, 30, 565, 330), pixmap=_drawing(535, 300, 40), keep_proportion=False)
    page.insert_text((60, 70), _NAME, color=_WHITE, fontsize=16)
    page.insert_textbox((60, 360, 535, 800), _BODY * 8, fontsize=10)


def _typed(page: Any) -> None:
    page.insert_textbox((60, 60, 535, 800), _BODY * 8, fontsize=10)


def _hidden_words(page: Any) -> None:
    _typed(page)
    page.insert_text((60, 820), _NAME, color=_WHITE)


def _sheet(share: float) -> Draw:
    """The picture of a paper on ``share`` of the page with the scanner's reading in white on it."""

    def _draw(page: Any) -> None:
        side = (1 - share**0.5) / 2
        left, top = side * 595, side * 842
        box = (left, top, 595 - left, 842 - top)
        pixmap = _drawing(400 + page.number, 560)
        page.insert_image(box, pixmap=pixmap, keep_proportion=False)
        for row in range(int((box[3] - box[1] - 30) / 25)):
            place = (left + 10, top + 20 + 25 * row)
            words = f"{_READ_BY_A_SCANNER} {page.number} {row}"
            page.insert_text(place, words, fontsize=10, color=_WHITE)

    return _draw


def test_a_page_with_its_picture_names_the_words_left_out_of_its_text(tmp_path: Path) -> None:
    bundle = generate_bundle(_pdf(tmp_path / "report.pdf", _name_on_a_photo, _typed), "smart")
    first, second = bundle["pages"]
    assert first["images"] and "20121212-1212" not in first["text"]
    assert "20121212-1212" in first["all_text"] and "Normalspanningen" in first["all_text"]
    assert "all_text" not in second


def test_a_page_without_its_picture_names_no_more_than_its_text(tmp_path: Path) -> None:
    """The words left out are then nowhere to be seen."""
    bundle = generate_bundle(_pdf(tmp_path / "report.pdf", _hidden_words, _typed), "smart")
    first, _ = bundle["pages"]
    assert not first["images"] and "20121212-1212" not in first["text"]
    assert "all_text" not in first


def _short_cover(page: Any) -> None:
    """A cover with fewer letters than a page needs to count as typed."""
    page.insert_text((60, 80), _NAME, fontsize=14)


def test_a_short_typed_page_whose_text_is_cleared_names_its_words(tmp_path: Path) -> None:
    """The grading text stays empty, as before: only the check of the name gets the words."""
    bundle = generate_bundle(_pdf(tmp_path / "report.pdf", _short_cover, _typed), "smart")
    first, second = bundle["pages"]
    assert first["images"] and first["text"] == ""
    assert "20121212-1212" in first.get("all_text", "")
    assert "all_text" not in second


def test_a_short_typed_page_sent_with_its_text_names_no_more(tmp_path: Path) -> None:
    """In the mode that sends every page with its picture and its text, the text has every word."""
    bundle = generate_bundle(_pdf(tmp_path / "report.pdf", _short_cover, _typed), "multimodal")
    first, _ = bundle["pages"]
    assert first["images"] and "20121212-1212" in first["text"]
    assert "all_text" not in first


def test_a_page_without_any_typed_word_names_none(tmp_path: Path) -> None:
    """A photo of a handwritten sheet, as a phone makes it: nothing is typed on it."""

    def _photo(page: Any) -> None:
        page.insert_image(page.rect, pixmap=_drawing(595 + page.number, 842))

    bundle = generate_bundle(_pdf(tmp_path / "photos.pdf", _photo, _photo), "smart")
    assert [(page["text"], bool(page["images"])) for page in bundle["pages"]] == [("", True)] * 2
    assert not any("all_text" in page for page in bundle["pages"])


@pytest.mark.parametrize("strategy", ["smart", "multimodal"])
def test_a_scan_whose_text_is_taken_away_names_no_words(tmp_path: Path, strategy: str) -> None:
    def _scan(page: Any) -> None:
        page.insert_image(page.rect, pixmap=_drawing(595 + page.number, 842))
        page.insert_text((60, 300), f"{_READ_BY_A_SCANNER} {page.number}", render_mode=3)

    bundle = generate_bundle(_pdf(tmp_path / "scan.pdf", _scan, _scan), strategy)
    assert [page["text"] for page in bundle["pages"]] == ["", ""]
    assert not any("all_text" in page for page in bundle["pages"])


@pytest.mark.parametrize("kept", ["scan-text-6", "scan-text-7", "scan-text-8"])
def test_a_bundle_kept_by_the_agent_before_is_made_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kept: str
) -> None:
    """0.5.7 as first built kept bundles without ``all_text`` under the reading "scan-text-6".

    Under "scan-text-7" it sent white words under a row of outlined letters, and the scanner's
    text of a turned scan with a unit of its own. Under "scan-text-8" a typed page with few
    words went out in the mode "smart" without its words.
    """
    source = _pdf(tmp_path / "report.pdf", _typed)
    now = get_cache_key(source, "smart", 150, None)
    monkeypatch.setattr(grading_bundle, "_PAGE_READING", kept)
    assert get_cache_key(source, "smart", 150, None) != now


@pytest.mark.parametrize(("share", "named"), [(0.5, None), (0.65, None), (0.9, [1, 2, 3])])
def test_a_sheet_sent_without_its_picture_keeps_what_the_scanner_read(
    tmp_path: Path, share: float, named: list[int] | None
) -> None:
    bundle = generate_bundle(_pdf(tmp_path / "scan.pdf", *[_sheet(share)] * 3), "text_only")
    for number, page in enumerate(bundle["pages"]):
        assert not page["images"]
        assert f"{_READ_BY_A_SCANNER} {number} 3" in page["text"]
        assert "all_text" not in page
    assert bundle["metadata"].get("typed_over_pictures") == named


def test_a_sheet_sent_with_its_picture_goes_without_the_white_words(tmp_path: Path) -> None:
    bundle = generate_bundle(_pdf(tmp_path / "scan.pdf", *[_sheet(0.5)] * 3), "smart")
    assert [(page["text"], bool(page["images"])) for page in bundle["pages"]] == [("", True)] * 3


def test_hidden_words_of_a_typed_page_stay_out_without_a_picture(tmp_path: Path) -> None:
    """A page with a few typed words is no sheet: what nobody sees on it is not sent in any mode."""

    def _short(page: Any) -> None:
        page.insert_text((60, 60), "Se bilaga.")
        page.insert_text((60, 300), _NAME + " " + _BODY, color=_WHITE)

    bundle = generate_bundle(_pdf(tmp_path / "report.pdf", _short), "text_only")
    assert bundle["pages"][0]["text"].strip() == "Se bilaga."
