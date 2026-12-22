"""A teacher's comment is never signed with an English label on a non-English exam.

Defect class: English label in a student-visible PDF. The browser sends no
``grader_name`` to the agent, so every comment a teacher added (and every edited
comment without an author) was signed "Teacher", also on a Swedish exam. The
stored results JSON records the exam's feedback language; the author label must
follow it. With no recorded language the comment stays unsigned: no guess.

The assertions read the PDF's own author field (``/T``), which PDF viewers show.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from aems_pdf_annotator import (
    AnnotationColor,
    AnnotationSource,
    AnnotationType,
    BBox,
    PDFAnnotation,
    PDFAnnotator,
)
from aems_pdf_annotator._fitz import fitz

from aems_agent.annotation_crud import add_annotation, list_annotations, update_annotation

LABELS = {
    "en": "Teacher",
    "sv": "Lärare",
    "de": "Lehrkraft",
    "fr": "Enseignant",
    "es": "Docente",
    "zh": "教师",
    "ja": "教員",
}
COMMENT = {"page_index": 0, "content": "Bra resonemang", "type": "text", "color": "green"}


def _pdf(
    path: Path,
    author: Optional[str] = None,
    source: Optional[AnnotationSource] = None,
    kind: AnnotationType = AnnotationType.TEXT,
) -> Path:
    """A two-page PDF, with one comment by ``author`` when a ``source`` is given."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as doc:
        doc.new_page(width=612, height=792)
        doc.new_page(width=612, height=792)
        doc.save(str(path))
    if source is not None:
        with PDFAnnotator(path) as annotator:
            annotator.add_annotation(
                PDFAnnotation(
                    page_index=0,
                    bbox=BBox(x0=50, y0=100, x1=70, y1=120),
                    kind=kind,
                    color=AnnotationColor.GREEN,
                    comment="Ursprunglig",
                    source=source,
                    grader_name=author,
                )
            )
            annotator.save()
    return path


def _authors(path: Path) -> List[str]:
    with fitz.open(str(path)) as doc:
        return [str(a.info.get("title") or "") for page in doc for a in page.annots() or ()]


def _edit(path: Path, language: Optional[str], **payload: Any) -> List[str]:
    annotation_id = list_annotations(path)["annotations"]["0"][0]["id"]
    update_annotation(path, annotation_id, {"content": "Redigerad", **payload}, language=language)
    return _authors(path)


# --- create -----------------------------------------------------------------


@pytest.mark.parametrize("language", sorted(LABELS))
def test_a_new_comment_is_signed_in_the_exam_language(tmp_path: Path, language: str) -> None:
    path = _pdf(tmp_path / "a.pdf")
    add_annotation(path, COMMENT, language=language)
    assert _authors(path) == [LABELS[language]]


@pytest.mark.parametrize("tag", ["sv-SE", "SV_se", " sv "])
def test_a_language_tag_is_reduced_to_its_base(tmp_path: Path, tag: str) -> None:
    path = _pdf(tmp_path / "a.pdf")
    add_annotation(path, COMMENT, language=tag)
    assert _authors(path) == ["Lärare"]


@pytest.mark.parametrize("language", [None, "", "auto", "fi"])
def test_a_new_comment_is_unsigned_when_the_language_is_unknown(
    tmp_path: Path, language: Optional[str]
) -> None:
    path = _pdf(tmp_path / "a.pdf")
    result = add_annotation(path, COMMENT, language=language)
    assert result["annotation"]["content"] == COMMENT["content"]
    assert _authors(path) == [""]


@pytest.mark.parametrize(
    "sent, stored",
    [("Anna Berg", "Anna Berg"), ("  ", "Lärare"), ("Teacher", "Lärare")],
)
def test_a_sent_name_is_kept_unless_it_is_the_english_label(
    tmp_path: Path, sent: str, stored: str
) -> None:
    path = _pdf(tmp_path / "a.pdf")
    add_annotation(path, {**COMMENT, "grader_name": sent}, language="sv")
    assert _authors(path) == [stored]


# --- edit -------------------------------------------------------------------


@pytest.mark.parametrize(
    "existing, language, expected",
    [
        ("Teacher", "sv", "Lärare"),  # signed by an earlier agent
        (None, "sv", "Lärare"),
        ("Anna Berg", "sv", "Anna Berg"),
        ("Teacher", "en", "Teacher"),
        (None, "en", "Teacher"),
        (None, None, ""),
        ("Anna Berg", None, "Anna Berg"),
    ],
)
def test_editing_a_teacher_comment(
    tmp_path: Path, existing: Optional[str], language: Optional[str], expected: str
) -> None:
    path = _pdf(tmp_path / "a.pdf", existing, AnnotationSource.HUMAN)
    assert _edit(path, language) == [expected]


# --- an AI comment the teacher edits ----------------------------------------
#
# Defect class: the student reads the teacher's words under the AI's signature. AEMS signs an
# edited AI comment with the teacher's label (``edited_annotation_author.py`` on the server), but
# "Save PDF" downloads the agent's file, where the comment was still signed "AEMS".


@pytest.mark.parametrize("language", sorted(LABELS))
def test_an_edited_ai_comment_is_signed_by_the_teacher(tmp_path: Path, language: str) -> None:
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI)
    assert _authors(path) == ["AEMS"]
    assert _edit(path, language, source="HUMAN") == [LABELS[language]]


@pytest.mark.parametrize(
    "change",
    [
        {"content": "Redigerad"},
        {"color": "red"},
        {"rect": [200, 600, 220, 620]},
        {"rect": [200, 600, 220, 620], "page_index": 1},
        {"source": "HUMAN"},
    ],
    ids=["text", "colour", "move", "move-to-another-page", "ownership"],
)
def test_every_change_of_an_ai_comment_signs_it(tmp_path: Path, change: Dict[str, Any]) -> None:
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI)
    annotation_id = list_annotations(path)["annotations"]["0"][0]["id"]
    result = update_annotation(path, annotation_id, change, language="sv")
    assert _authors(path) == ["Lärare"]
    assert result["annotation"]["grader_name"] == "Lärare"


def test_changing_the_lines_of_an_ai_highlight_signs_it(tmp_path: Path) -> None:
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI, AnnotationType.HIGHLIGHT)
    lines = {"quads": [[50, 672, 90, 692], [50, 650, 70, 670]], "anchor_text": "två rader"}
    assert _edit(path, "sv", **lines) == ["Lärare"]


def test_an_ai_text_that_is_put_back_is_signed_aems_again(tmp_path: Path) -> None:
    """Undo of the edit, then redo."""
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI)
    assert _edit(path, "sv", source="HUMAN") == ["Lärare"]
    assert _edit(path, "sv", content="Ursprunglig", source="AI") == ["AEMS"]
    assert _edit(path, "sv", source="HUMAN") == ["Lärare"]


def test_an_ai_comment_that_did_not_change_stays_aems(tmp_path: Path) -> None:
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI)
    assert _edit(path, "sv", content="Ursprunglig", is_verdict=True) == ["AEMS"]


@pytest.mark.parametrize("language", [None, "auto", "fi"])
def test_an_edited_ai_comment_stays_aems_when_the_language_is_unknown(
    tmp_path: Path, language: Optional[str]
) -> None:
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI)
    assert _edit(path, language, source="HUMAN") == ["AEMS"]


def test_an_edit_by_an_earlier_agent_is_signed_at_the_next_edit(tmp_path: Path) -> None:
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI)
    assert _edit(path, None, source="HUMAN") == ["AEMS"]  # what 0.5.3 left
    assert _edit(path, "sv", content="Redigerad igen") == ["Lärare"]


def test_a_name_on_an_edited_ai_comment_is_kept(tmp_path: Path) -> None:
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI)
    assert _edit(path, "sv", source="HUMAN", grader_name="Anna Berg") == ["Anna Berg"]
    assert _edit(path, "sv", content="Redigerad igen") == ["Anna Berg"]


@pytest.mark.parametrize("source", [AnnotationSource.AI, AnnotationSource.HUMAN])
def test_a_role_after_a_name_is_left_out_on_every_comment(
    tmp_path: Path, source: AnnotationSource
) -> None:
    path = _pdf(tmp_path / "a.pdf", None, source)
    edited = _edit(path, "sv", source="HUMAN", grader_name="Anna Berg (Teacher)")
    assert edited == ["Anna Berg"]


# --- through the routes: the language comes from the stored results ---------


def _store_results(storage: Path, text: str) -> None:
    results = storage / "_data" / "a1" / "results" / "s1.json"
    results.parent.mkdir(parents=True, exist_ok=True)
    results.write_text(text, encoding="utf-8")


def _headers(auth_headers: Dict[str, str]) -> Dict[str, str]:
    return {**auth_headers, "X-AEMS-Annotation-Contract-Version": "1"}


@pytest.mark.parametrize(
    "stored, expected",
    [
        (json.dumps({"annotation_language": "sv"}), "Lärare"),
        (json.dumps({"annotation_language": "en"}), "Teacher"),
        (json.dumps({"grade": 5}), ""),
        (json.dumps({"annotation_language": 7}), ""),
        (json.dumps(["not", "an", "object"]), ""),
        ("{broken", ""),
        (None, ""),
    ],
    ids=["sv", "en", "no-language", "not-text", "not-object", "broken", "no-results"],
)
def test_the_create_route_signs_in_the_stored_language(
    agent_client: Any,
    auth_headers: Dict[str, str],
    tmp_storage_path: Path,
    stored: Optional[str],
    expected: str,
) -> None:
    path = _pdf(tmp_storage_path / "a1" / "s1" / "submission_annotated.pdf")
    if stored is not None:
        _store_results(tmp_storage_path, stored)

    response = agent_client.post("/annotations/a1/s1", json=COMMENT, headers=_headers(auth_headers))

    assert response.status_code == 201
    assert _authors(path) == [expected]


def test_the_edit_route_signs_in_the_stored_language(
    agent_client: Any, auth_headers: Dict[str, str], tmp_storage_path: Path
) -> None:
    path = _pdf(
        tmp_storage_path / "a1" / "s1" / "submission_annotated.pdf",
        "Teacher",
        AnnotationSource.HUMAN,
    )
    _store_results(tmp_storage_path, json.dumps({"annotation_language": "sv"}))
    annotation_id = list_annotations(path)["annotations"]["0"][0]["id"]

    response = agent_client.put(
        f"/annotations/a1/s1/{annotation_id}",
        json={"content": "Redigerad"},
        headers=_headers(auth_headers),
    )

    assert response.status_code == 200
    assert response.json()["annotation"]["grader_name"] == "Lärare"
    assert _authors(path) == ["Lärare"]


@pytest.mark.parametrize(
    ("author_name", "expected"),
    [("Karin Lind", "Karin Lind"), ("Teacher", "Lärare"), ("", "Lärare")],
)
def test_undoing_a_delete_keeps_the_comments_author(
    tmp_path: Path, author_name: str, expected: str
) -> None:
    """The browser re-creates a deleted comment with its old author in ``author_name``."""
    pdf = _pdf(tmp_path / "a.pdf")
    add_annotation(pdf, {**COMMENT, "author_name": author_name}, language="sv")
    with fitz.open(str(pdf)) as doc:
        authors = [a.info.get("title") for page in doc for a in page.annots() or ()]
    assert authors == [expected]
