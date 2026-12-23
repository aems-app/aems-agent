# SPDX-License-Identifier: AGPL-3.0-or-later

"""On a turned scan the AI's markers and verdict star landed elsewhere or off the page."""

import json
from pathlib import Path
from typing import Any

import pytest
from aems_pdf_annotator._fitz import fitz
from aems_pdf_annotator.annotation_geometry import annotation_rect, to_pdf_space
from aems_pdf_annotator.contract import feedback_items_to_annotations

from aems_agent.annotate import generate_annotated_pdf


def _shown_place(rendered: bool, painted_by_server: bool, tmp_path: Path, rotation: int) -> Any:
    """Paint one star placed at (0.87, 0.6) and return where it is drawn, as a share of the page."""
    source = tmp_path / "a" / "s" / "submission.pdf"
    source.parent.mkdir(parents=True)
    with fitz.open() as doc:
        page = doc.new_page(width=595, height=842)
        page.set_rotation(rotation)
        size, to_pdf = (page.rect.width, page.rect.height), page.derotation_matrix
        doc.save(source)
    results = tmp_path / "_data" / "a" / "results" / "s.json"
    results.parent.mkdir(parents=True)
    payload: dict[str, Any] = {
        "annotation_contract_version": 1,
        "coordinate_space": "visual_top_left_normalized_v1",
        "feedback_items": [
            {
                "check_id": "Q1",
                "page": 1,
                "x_normalized": 0.87,
                "y_normalized": 0.6,
                "comment": "Task 1: 7/10",
                "priority": "low",
                "verdict": "PASS",
                "is_verdict": True,
            }
        ],
    }
    if rendered:
        (star,) = feedback_items_to_annotations(payload["feedback_items"], [size])
        if painted_by_server:
            to_pdf_space(star, *size, rotation, to_pdf)
            payload["annotated_pdf_path"] = "graded/s_annotated.pdf"
        payload["rendered_annotations"] = [star.model_dump(mode="json")]
    results.write_text(json.dumps(payload))
    generate_annotated_pdf(tmp_path, "a", "s")
    with fitz.open(source.with_name("submission_annotated.pdf")) as doc:
        page = doc[0]
        (note,) = page.annots()
        shown = annotation_rect(page, note) * page.rotation_matrix
        return shown.x0 / page.rect.width, shown.y0 / page.rect.height


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(
    ("rendered", "painted_by_server"),
    [(False, False), (True, False), (True, True)],
    ids=["feedback only", "as the server sends it", "from the server's own PDF"],
)
def test_the_star_is_drawn_at_its_place_on_the_page_as_shown(
    tmp_path: Path, rotation: int, rendered: bool, painted_by_server: bool
) -> None:
    """The server sends rendered places as on the page as shown; its own PDF has converted ones."""
    x, y = _shown_place(rendered, painted_by_server, tmp_path, rotation)
    assert abs(x - 0.87) < 0.03
    assert abs(y - 0.6) < 0.03
