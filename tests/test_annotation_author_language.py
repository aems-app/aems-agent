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
) -> Path:
    """A one-page PDF, with one comment by ``author`` when a ``source`` is given."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with fitz.open() as doc:
        doc.new_page(width=612, height=792)
        doc.save(str(path))
    if source is not None:
        with PDFAnnotator(path) as annotator:
            annotator.add_annotation(
                PDFAnnotation(
                    page_index=0,
                    bbox=BBox(x0=50, y0=100, x1=70, y1=120),
                    kind=AnnotationType.TEXT,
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


def test_editing_an_unsigned_ai_comment_never_signs_it_in_english(tmp_path: Path) -> None:
    """The writer signs AI-created markers "AEMS" (older pins: with the given name)."""
    path = _pdf(tmp_path / "a.pdf", None, AnnotationSource.AI)
    assert _edit(path, "sv", source="HUMAN")[0] in {"AEMS", "Lärare"}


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
