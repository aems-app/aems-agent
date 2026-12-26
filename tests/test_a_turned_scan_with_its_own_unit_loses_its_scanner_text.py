"""The pages of AEMS's test of the same name, bundled by the agent.

Defect class: A TURNED SCAN WITH ITS OWN UNIT KEPT ITS SCANNER TEXT AND WAS READ AS TYPED (1226G-READING-3).

A page can say that its unit is not 1/72 inch (/UserUnit). ``derotation_matrix`` shifts by the size
of the page without that unit, so the page before it is turned was placed beside itself. The picture
of a scanned sheet then no longer filled it: the scanner's text stayed, and a handwritten sheet was
graded from what the scanner had guessed.
"""

from collections.abc import Callable
from typing import Any

import fitz  # PyMuPDF
import pytest

from aems_agent import scan_text_layer
from aems_agent.scan_text_layer import remove_scan_text_layer, sheets_without_text
from tests.test_scan_text_layer import HIDDEN, SEEN, _full_page, _hidden, _strips, _typed

Step = Callable[[Any], None]
TURNS = [0, 90, 180, 270]
UNITS = [None, 2, 0.5]
CROP = (20, 30, 575, 822)


def _document(
    pages: int, *steps: Step, rotation: int = 0, unit: float | None = None, crop: Any = None
) -> Any:
    document = fitz.open()
    for _ in range(pages):
        page = document.new_page(width=595, height=842)
        for step in steps:
            step(page)
        if crop:
            page.set_cropbox(fitz.Rect(*crop))
        if unit:
            document.xref_set_key(page.xref, "UserUnit", str(unit))
        page.set_rotation(rotation)
    return document


def _text_and_pixels(page: Any) -> tuple[str, bytes]:
    return page.get_text().strip(), bytes(page.get_pixmap(dpi=100).samples)


@pytest.mark.parametrize(
    ("steps", "left"),
    [
        ([_full_page, _hidden], ""),
        ([_strips, _hidden], ""),
        ([_typed, _full_page], ""),
        ([_full_page, _hidden, _typed], SEEN),
    ],
    ids=["picture", "strips", "under-the-picture", "stamp"],
)
@pytest.mark.parametrize("rotation", TURNS)
@pytest.mark.parametrize("unit", UNITS, ids=["usual unit", "unit 2", "unit 0.5"])
def test_a_scan_loses_the_text_nobody_sees_at_every_turn_and_unit(
    steps: list[Step], left: str, rotation: int, unit: float | None
) -> None:
    with _document(1, *steps, rotation=rotation, unit=unit) as made:
        content = made.tobytes()
    with fitz.open(stream=content, filetype="pdf") as document:
        text, pixels = _text_and_pixels(document[0])
        assert text and text != left, "the page has no scanner text: adapt this test"

        assert remove_scan_text_layer(document, content) == [1]

        assert _text_and_pixels(document[0]) == (left, pixels)


def _margin_stamp(page: Any) -> None:
    page.insert_text((60, 40), f"Tentamen 2026-01-12  Inskannad av tentamensservice  {HIDDEN}")


@pytest.mark.parametrize("rotation", TURNS)
@pytest.mark.parametrize("unit", UNITS, ids=["usual unit", "unit 2", "unit 0.5"])
def test_a_stamp_in_the_margin_of_one_sheet_is_found_at_every_turn_and_unit(
    rotation: int, unit: float | None
) -> None:
    """One sheet has nothing to compare its words with: only the margins tell."""
    with _document(1, _full_page, _margin_stamp, rotation=rotation, unit=unit) as document:
        assert sheets_without_text(document) == {1}


@pytest.mark.parametrize("rotation", TURNS)
@pytest.mark.parametrize("unit", UNITS, ids=["usual unit", "unit 2", "unit 0.5"])
def test_a_typed_line_across_one_sheet_is_no_stamp_at_any_turn_and_unit(
    rotation: int, unit: float | None
) -> None:
    def _across(page: Any) -> None:
        page.insert_text((60, 400), f"Tentamen 2026-01-12  Inskannad av tentamensservice  {HIDDEN}")

    with _document(1, _full_page, _across, rotation=rotation, unit=unit) as document:
        assert sheets_without_text(document) == set()


@pytest.mark.parametrize("is_cropped", [False, True], ids=["whole", "cropped"])
@pytest.mark.parametrize("rotation", TURNS)
@pytest.mark.parametrize("size", [(595, 842), (595.276, 841.89), (612, 792), (1191, 842)])
def test_a_page_with_the_usual_unit_is_placed_before_its_turn_as_before(
    size: tuple[float, float], rotation: int, is_cropped: bool
) -> None:
    """What ``derotation_matrix`` gave is right there, and nothing of an ordinary scan may change."""
    document = fitz.open()
    page = document.new_page(width=size[0], height=size[1])
    if is_cropped:
        page.set_cropbox(fitz.Rect(20, 30, size[0] - 20, size[1] - 20))
    page.set_rotation(rotation)
    page = fitz.open("pdf", document.tobytes())[0]

    before = page.rect * page.derotation_matrix
    assert [tuple(place) for place in scan_text_layer._places_to_clear(page)] == [
        pytest.approx(tuple(before), abs=1e-9)
    ]


@pytest.mark.parametrize("crop", [None, CROP], ids=["whole", "cropped"])
@pytest.mark.parametrize("rotation", TURNS)
@pytest.mark.parametrize("unit", [2, 0.5])
def test_a_page_with_its_own_unit_is_cleared_where_its_content_is(
    unit: float, rotation: int, crop: Any
) -> None:
    with _document(1, _full_page, rotation=rotation, unit=unit, crop=crop) as made:
        page = fitz.open("pdf", made.tobytes())[0]
    picture = next(fitz.Rect(box) for kind, box in page.get_bboxlog() if kind == "fill-image")
    (paper,) = scan_text_layer._places_to_clear(page)
    assert (paper & picture).get_area() == pytest.approx(paper.get_area(), rel=1e-6)
