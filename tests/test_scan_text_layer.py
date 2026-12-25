"""A scanned page is bundled without the text a scanner put behind its picture.

The server grades a "searchable PDF" without that text (AEMS pdf/scan_text_layer.py); the desktop
agent has to hand over the same pages, or a handwritten booklet counts as printed there.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

import fitz  # PyMuPDF
import pytest

from aems_agent import grading_bundle, scan_text_layer
from aems_agent.grading_bundle import generate_bundle

HIDDEN = "Uppgift 1 Jamvikt ger N1 sln30 - N2 = O och sedan foljer M = F L / 4 samt svar"
SEEN = "Inkommet 2026-01-12"
STAMP = "Tentamen 2026-01-12  Kod 0042-ABC  Inskannad av tentamensservice, blad 1"
PICTURES = ["multimodal", "smart"]  # the modes that send a picture of a page

Step = Callable[[Any], None]


def _picture() -> Any:
    with fitz.open() as document:
        page = document.new_page(width=595, height=842)
        for row in range(10):
            page.draw_line((80, 200 + 40 * row), (500, 230 + 40 * row), width=2)
        return page.get_pixmap(dpi=72)


def _hidden(page: Any) -> None:
    page.insert_text((80, 300), HIDDEN, render_mode=3)


def _full_page(page: Any) -> None:
    page.insert_image(page.rect, pixmap=_picture())


def _strips(page: Any) -> None:
    for top in range(0, 842, 100):
        box = (0, top, 595, min(842, top + 100))
        page.insert_image(box, pixmap=_picture(), keep_proportion=False)


def _figure(page: Any) -> None:
    page.insert_image((100, 100, 400, 400), pixmap=_picture())


def _large_figure(page: Any) -> None:
    page.insert_image((40, 140, 555, 800), pixmap=_picture(), keep_proportion=False)


def _typed(page: Any) -> None:
    page.insert_text((80, 80), SEEN)


def _stamp(page: Any) -> None:
    page.insert_text((80, 80), STAMP)


def _title(page: Any) -> None:
    page.insert_text((80, 400), STAMP)


def _answer(page: Any) -> None:
    for row in range(15):
        page.insert_text(
            (80, 150 + 20 * row), f"Rad {row}: kraften delad med arean ger spanningen."
        )


def _code_picture(page: Any) -> None:
    page.insert_image((500, 780, 560, 840), pixmap=_picture())


def _small_scan(page: Any) -> None:
    page.insert_image((40, 110, 555, 830), pixmap=_picture(), keep_proportion=False)


def _text_box(page: Any) -> None:
    page.add_freetext_annot((100, 400, 300, 450), SEEN, fontsize=12)


def _pdf(path: Path, *pages: list[Step], rotation: int = 0) -> Path:
    with fitz.open() as document:
        for steps in pages:
            page = document.new_page(width=595, height=842)
            for step in steps:
                step(page)
            page.set_rotation(rotation)
        document.save(path)
    return path


def _texts_of(bundle: dict[str, Any]) -> list[str]:
    return [page["text"].strip() for page in bundle["pages"]]


def _bundled(path: Path, strategy: str) -> list[str]:
    return _texts_of(generate_bundle(path, strategy=strategy))


def _texts(path: Path) -> list[str]:
    """The text left on each page once the scanner's text is taken out of the document."""
    content = path.read_bytes()
    with fitz.open(stream=content) as document:
        scan_text_layer.remove_scan_text_layer(document, content)
        return [page.get_text("text").strip() for page in document]


def _as_it_is(path: Path) -> list[str]:
    with fitz.open(path) as document:
        return [page.get_text("text") for page in document]


@pytest.mark.parametrize(
    ("steps", "left"),
    [
        ([_full_page, _hidden], ""),
        ([_strips, _hidden], ""),
        ([_typed, _full_page], ""),  # the text lies under the picture
        ([_full_page, _hidden, _typed], SEEN),  # a stamp on the scan is part of the paper
        ([_full_page, _hidden, _text_box], SEEN),  # and so is a box typed on it
    ],
    ids=["picture", "strips", "under-the-picture", "stamp", "text-box"],
)
@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_a_scan_loses_the_text_nobody_sees(
    tmp_path: Path, steps: list[Step], left: str, rotation: int
) -> None:
    source = _pdf(tmp_path / "scan.pdf", steps, rotation=rotation)
    content = source.read_bytes()

    assert _texts(source) == [left]
    assert source.read_bytes() == content


@pytest.mark.parametrize(
    ("steps", "left"),
    [
        ([_full_page], ""),
        ([_full_page, _typed], SEEN),
        ([_typed], SEEN),
        ([_typed, _hidden], f"{SEEN}\n{HIDDEN}"),
        ([_typed, _figure, _hidden], f"{SEEN}\n{HIDDEN}"),
        ([_typed, _large_figure, _hidden], f"{SEEN}\n{HIDDEN}"),
    ],
    ids=["plain-scan", "stamped-scan", "typed", "typed-hidden", "typed-figure", "typed-large"],
)
def test_every_other_page_is_left_as_it_is(tmp_path: Path, steps: list[Step], left: str) -> None:
    assert _texts(_pdf(tmp_path / "report.pdf", steps)) == [left]


@pytest.mark.parametrize("strategy", PICTURES)
def test_only_the_scanned_pages_of_a_file_change(tmp_path: Path, strategy: str) -> None:
    source = _pdf(tmp_path / "mixed.pdf", [_full_page, _hidden], [_typed, _hidden])

    assert _bundled(source, strategy) == ["", f"{SEEN}\n{HIDDEN}"]


@pytest.mark.parametrize(
    "pages",
    [
        [[_full_page, _hidden]],
        [[_full_page, _hidden, _typed], [_full_page, _hidden, _typed]],
        [[_typed, _hidden], [_full_page, _hidden]],
    ],
    ids=["scan", "stamped-scan", "typed-then-scan"],
)
def test_pure_ocr_sends_a_scan_with_the_scanners_text(
    tmp_path: Path, pages: list[list[Step]]
) -> None:
    """Defect: a page sent with neither text nor picture.

    No picture goes out in this mode. Without the scanner's text the server had nothing to read:
    the answer on the page counted as not handed in, or the whole booklet was refused.
    """
    source = _pdf(tmp_path / "scan.pdf", *pages)

    bundle = generate_bundle(source, strategy="text_only")

    assert [page["text"] for page in bundle["pages"]] == _as_it_is(source)
    assert all(HIDDEN in page["text"] for page in bundle["pages"])
    assert all(page["images"] == [] and not page["needs_ocr"] for page in bundle["pages"])


@pytest.mark.parametrize("strategy", PICTURES)
@pytest.mark.parametrize("seen", [_typed, _stamp, _text_box], ids=["short", "long", "text-box"])
def test_a_stamped_scan_is_sent_as_its_picture_alone(
    tmp_path: Path, seen: Step, strategy: str
) -> None:
    """Defect: a scan sent with its printed stamp as the text of the page.

    The server reads a page from its picture only when the page comes with a picture and no
    text (AEMS grading/prepared_page_routing.py, image_only_prepared_pages). With the stamp as
    its text the page passed for a typed one: no task was found in it and the booklet was refused.
    """
    assert len(STAMP) >= grading_bundle._MIN_TEXT_LENGTH > len(SEEN)
    sheet = [_full_page, _hidden, seen]
    source = _pdf(tmp_path / "scan.pdf", sheet, sheet)

    bundle = generate_bundle(source, strategy=strategy)

    assert bundle["metadata"]["has_handwriting"] is True
    for page in bundle["pages"]:
        assert page["text"] == ""
        assert page["images"] == [page["image_base64"]] and page["image_base64"]
        assert page["needs_ocr"] and page["has_handwriting"]


@pytest.mark.parametrize("strategy", PICTURES)
def test_a_stamped_scan_without_scanner_text_is_sent_as_its_picture_alone(
    tmp_path: Path, strategy: str
) -> None:
    """Defect: with the stamp as the text of its pages the booklet was refused."""
    sheet = [_full_page, _stamp]
    bundle = generate_bundle(_pdf(tmp_path / "scan.pdf", sheet, sheet), strategy=strategy)

    for page in bundle["pages"]:
        assert page["text"] == "" and page["image_base64"]
        assert page["needs_ocr"] and page["has_handwriting"]


@pytest.mark.parametrize("strategy", PICTURES)
@pytest.mark.parametrize(
    "sheet",
    [
        [_full_page, _stamp],
        [_full_page, _stamp, _code_picture],
        [_full_page, _title, _code_picture],
        [_small_scan, _stamp],
        [_full_page, _typed],
    ],
    ids=["stamp", "code-after-it", "across-the-sheet", "small-scan", "short"],
)
def test_the_stamped_sheets_behind_typed_pages_are_sent_as_pictures(
    tmp_path: Path, sheet: list[Step], strategy: str
) -> None:
    """Defect: with as many typed pages as sheets the stamp was sent as the text of the sheets."""
    source = _pdf(tmp_path / "scan.pdf", [_answer], [_answer], sheet, sheet)

    texts = _bundled(source, strategy)

    assert texts[0] and texts[1] and texts[2:] == ["", ""]


@pytest.mark.parametrize("strategy", PICTURES)
def test_the_title_on_a_reports_cover_is_no_stamp(tmp_path: Path, strategy: str) -> None:
    source = _pdf(tmp_path / "report.pdf", [_full_page, _title], [_stamp, _figure])

    assert _bundled(source, strategy) == [STAMP, STAMP]


@pytest.mark.parametrize("strategy", PICTURES)
def test_a_typed_page_keeps_its_text_when_a_hidden_line_goes(tmp_path: Path, strategy: str) -> None:
    """Defect: a page typed on a background lost all its text for one line nobody sees."""
    source = _pdf(tmp_path / "typed.pdf", [_full_page, _hidden, _answer], [_answer])

    first, second = _bundled(source, strategy)

    assert first == second and "Rad 14" in first


def test_a_scan_that_begins_late_in_its_file_loses_the_scanners_text_too(tmp_path: Path) -> None:
    """Such a file opens only under its .pdf name, also when its pages are looked at again."""
    source = _pdf(tmp_path / "scan.pdf", [_full_page, _hidden, _typed])
    source.write_bytes(b"X-Mail: y\r\n" * 460 + source.read_bytes())

    (page,) = generate_bundle(source, strategy="smart")["pages"]

    assert page["text"] == "" and page["image_base64"]


def test_a_scan_with_scanner_text_counts_as_handwritten(tmp_path: Path) -> None:
    """The scanner's reading is long enough to pass for a typed page: no picture was sent."""
    source = _pdf(tmp_path / "scan.pdf", [_full_page, _hidden], [_full_page, _hidden])
    plain = _pdf(tmp_path / "plain.pdf", [_full_page], [_full_page])

    bundle, same = generate_bundle(source, strategy="smart"), generate_bundle(plain, "smart")

    assert bundle["metadata"]["has_handwriting"] is True
    for page, other in zip(bundle["pages"], same["pages"], strict=True):
        assert page["has_handwriting"] and page["needs_ocr"]
        assert page["image_base64"] == other["image_base64"]
        assert {**page, "images": [], "image_base64": ""} == {
            **other,
            "images": [],
            "image_base64": "",
        }


def test_a_bundle_kept_by_an_earlier_agent_is_made_again(tmp_path: Path) -> None:
    """The earlier agent kept the scanner's text under the same file name and contents."""
    source = _pdf(tmp_path / "scan.pdf", [_full_page, _hidden])
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    key = hashlib.sha256(f"{digest}|.pdf|smart:150:None".encode()).hexdigest()
    kept = {
        "bundle_version": 1,
        "strategy": "smart",
        "pages": [{"page_number": 1, "text": HIDDEN}],
        "source_pdf_sha256": digest,
    }
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / f"smart_150_None_{key}.json").write_text(json.dumps(kept), encoding="utf-8")

    assert _texts_of(generate_bundle(source, strategy="smart", cache_dir=cache)) == [""]


def test_a_typed_line_between_two_pictures_stays(tmp_path: Path) -> None:
    """It lies under a picture in the file and is seen on the page: taking it changes the page."""
    assert _texts(_pdf(tmp_path / "scan.pdf", [_full_page, _typed, _figure])) == [SEEN]


def test_a_very_long_scan_is_compared_at_a_size_that_fits(tmp_path: Path) -> None:
    source = tmp_path / "long.pdf"
    with fitz.open() as document:
        page = document.new_page(width=300, height=12000)
        page.insert_image(page.rect, pixmap=_picture(), keep_proportion=False)
        _hidden(page)
        document.save(source)

    assert _texts(source) == [""]


def test_a_photo_is_bundled_as_it_is(tmp_path: Path) -> None:
    source = tmp_path / "photo.png"
    _picture().save(source)

    assert scan_text_layer.pages_with_a_layer(source.read_bytes()) == {}
    assert _texts(source) == [""]


def test_a_locked_pdf_is_left_alone(tmp_path: Path) -> None:
    source = tmp_path / "locked.pdf"
    with fitz.open() as document:
        page = document.new_page(width=595, height=842)
        _full_page(page)
        _hidden(page)
        document.save(source, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="1212", owner_pw="1212")

    assert scan_text_layer.pages_with_a_layer(source.read_bytes()) == {}


def test_a_file_whose_text_cannot_be_taken_out_is_bundled_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    source = _pdf(tmp_path / "scan.pdf", [_full_page, _hidden], [_answer])
    taken: list[int] = []

    def fails_on_the_second_page(page: Any, text: int) -> None:
        if taken:
            raise RuntimeError(HIDDEN)
        taken.append(page.number)
        page.add_redact_annot(page.rect, fill=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, text=text)

    monkeypatch.setattr(
        scan_text_layer, "pages_with_a_layer", lambda content: {0: 0, 1: 0}, raising=True
    )
    monkeypatch.setattr(scan_text_layer, "_remove_text", fails_on_the_second_page)

    with caplog.at_level("WARNING", logger=grading_bundle.logger.name):
        first, second = _bundled(source, "multimodal")

    assert first == HIDDEN and "Rad 14" in second

    assert taken == [0]
    assert "RuntimeError" in caplog.text and HIDDEN not in caplog.text
