# SPDX-License-Identifier: AGPL-3.0-or-later

"""On a turned scan the AI's markers and verdict star landed elsewhere or off the page."""

import json
from pathlib import Path

import pytest
from aems_pdf_annotator._fitz import fitz
from aems_pdf_annotator.annotation_geometry import annotation_rect

from aems_agent.annotate import generate_annotated_pdf


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_the_star_is_drawn_at_its_place_on_the_page_as_shown(tmp_path: Path, rotation: int) -> None:
    source = tmp_path / "a" / "s" / "submission.pdf"
    source.parent.mkdir(parents=True)
    with fitz.open() as doc:
        doc.new_page(width=595, height=842).set_rotation(rotation)
        doc.save(source)
    results = tmp_path / "_data" / "a" / "results" / "s.json"
    results.parent.mkdir(parents=True)
    results.write_text(
        json.dumps(
            {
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
        )
    )
    generate_annotated_pdf(tmp_path, "a", "s")
    with fitz.open(source.with_name("submission_annotated.pdf")) as doc:
        page = doc[0]
        (note,) = page.annots()
        shown = annotation_rect(page, note) * page.rotation_matrix
        assert abs(shown.x0 / page.rect.width - 0.87) < 0.03
        assert abs(shown.y0 / page.rect.height - 0.6) < 0.03
