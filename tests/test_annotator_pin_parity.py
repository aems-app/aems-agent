"""Offline PDFs written by the agent match the server path's annotator behaviour.

Defect class: annotator pin drift. The agent bundles its own copy of
``aems-pdf-annotator``; when that pin lags the copy the AEMS server vendors,
offline-graded PDFs differ from server-path PDFs for the same grading result.
At pin 5ddd86f the AI markers were authored with the teacher's name
(``/T`` = grader name, a privacy leak in the student's PDF) and native
textboxes with notation Helvetica cannot draw (Greek letters, subscripts)
carried no embedded font.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).parent))
from test_annotate import _create_submission_and_results  # noqa: E402


def test_ai_markers_are_authored_aems_not_the_teacher(tmp_path: Path) -> None:
    from aems_agent.annotate import generate_annotated_pdf

    _create_submission_and_results(tmp_path, "assign-1", "sub-1")
    results_path = tmp_path / "_data" / "assign-1" / "results" / "sub-1.json"
    results = json.loads(results_path.read_text(encoding="utf-8"))
    results["grader_name"] = "Jane Teacher"
    results_path.write_text(json.dumps(results), encoding="utf-8")

    generate_annotated_pdf(tmp_path, "assign-1", "sub-1", force=True)

    annotated = tmp_path / "assign-1" / "sub-1" / "submission_annotated.pdf"
    with pymupdf.open(annotated) as doc:
        titles = [annot.info.get("title") for annot in doc[0].annots()]
    assert titles == ["AEMS", "AEMS", "AEMS"]


def test_teacher_textbox_embeds_the_shared_sans_font(tmp_path: Path) -> None:
    from aems_agent.annotation_crud import add_annotation

    path = tmp_path / "textbox.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(path)

    add_annotation(
        path,
        {
            # Helvetica has no glyph for these, so the shared sans font must
            # carry them (plain-ASCII text keeps native Helvetica by design).
            "content": "τₘₐₓ = 2.9 MPa, ωₙ = 3 rad/s",
            "type": "textbox",
            "page_index": 0,
            "rect": [50, 700, 300, 760],
        },
    )

    with pymupdf.open(path) as doc:
        font_names = {
            doc.xref_get_key(xref, "BaseFont")[1]
            for xref in range(1, doc.xref_length())
            if doc.xref_get_key(xref, "Type")[1] == "/Font"
        }
    assert any("DejaVuSans" in name for name in font_names), font_names
