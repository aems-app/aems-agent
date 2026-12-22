"""Undoing a delete brings back the same annotation, not a new one that looks like it.

Defect class: one task, two scores in the student's PDF. The browser undoes a delete by
creating the comment again from what its page still knows. The agent read only the text, place,
colour and author of that request, so a restored verdict no longer belonged to its task: the
teacher changed its points, the summary on page 1 said "5/6" and the verdict on page 2 "6/6",
and the check of the points before an export could not see it (GUI check 2026-12-22, F3). The
same create lost the icon, the dates, the lines of a highlight and the colour of a text box.

The requests are the ones the AEMS page sends (``undoDeleteOperation``,
``undoDeleteMarkupOperation`` and ``markupCreateRequest`` in ``annotator-ui.js``;
``withVerdictUndo`` in ``verdict-undo.js`` adds the verdict fields). The assertions read the
PDF's own keys, which is what the student's viewer shows.
"""

from __future__ import annotations

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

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
from fastapi.testclient import TestClient

from aems_agent.app import create_app

GRADED_AT = datetime(2026, 1, 2, 3, 4, 5)
# Everything a comment is in the file, apart from the drawing made from it.
KEYS = (
    ["Subtype", "Rect", "QuadPoints", "InkList", "C", "CA", "Name", "NM", "F"]
    + ["T", "Subj", "Contents", "CreationDate", "M", "DA", "BS"]
)  # fmt: skip

VERDICT: Dict[str, Any] = {
    "kind": AnnotationType.TEXT,
    "icon": "Star",
    "check_id": "Q1_SUMMARY",
    "is_verdict": True,
    "comment": "5/6 p. Bra resonemang",
    "color": AnnotationColor.GREEN,
}
HIGHLIGHT: Dict[str, Any] = {
    "kind": AnnotationType.HIGHLIGHT,
    "check_id": "Q1-02",
    "anchor_text": "fel | tecken",
    "quads": [BBox(x0=100, y0=100, x1=300, y1=112), BBox(x0=60, y0=114, x1=200, y1=126)],
    "comment": "Kontrollera tecknet.",
    "color": AnnotationColor.RED,
}
TEACHER = {"source": AnnotationSource.HUMAN, "grader_name": "Lärare"}
KINDS: Dict[str, Dict[str, Any]] = {
    "verdict": VERDICT,
    "highlight": HIGHLIGHT,
    "yellow-cross": {
        "kind": AnnotationType.TEXT,
        "icon": "Cross",
        "check_id": "Q1-02",
        "comment": "Kontrollera tecknet.",
        "color": AnnotationColor.YELLOW,
    },
    "teacher-note": {
        **TEACHER,
        "kind": AnnotationType.TEXT,
        "comment": "Bra",
        "color": AnnotationColor.GREEN,
    },
    "underline": {
        **TEACHER,
        "kind": AnnotationType.UNDERLINE,
        "comment": "Se här",
        "color": AnnotationColor.AMBER,
    },
}


class Agent:
    """The running agent and one student's PDF, used through its routes."""

    def __init__(
        self, new_client: Callable[[], Any], headers: Dict[str, str], storage: Path
    ) -> None:
        self._new_client = new_client
        self.client = new_client()
        self.headers = {**headers, "X-AEMS-Annotation-Contract-Version": "1"}
        self.storage = storage
        self.path = storage / "a1" / "s1" / "submission_annotated.pdf"

    def start(
        self,
        *comments: Dict[str, Any],
        width: float = 612,
        rotation: int = 0,
        crop: Tuple[float, float, float, float] = (0, 0, 612, 792),
    ) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as doc:
            for _ in range(2):
                page = doc.new_page(width=width, height=792)
                if width == 612:
                    page.set_cropbox(fitz.Rect(*crop))
                page.set_rotation(rotation)
            doc.save(str(self.path))
        with PDFAnnotator(self.path) as annotator:
            for comment in comments:
                direction = {"textbox_rotation": comment.get("textbox_rotation", 0)}
                fields = {
                    "page_index": 0,
                    "bbox": BBox(x0=60, y0=100, x1=300, y1=126),
                    "created_at": GRADED_AT,
                    "source": AnnotationSource.AI,
                    **{key: comment[key] for key in comment if key not in direction},
                }
                assert annotator.add_annotation(PDFAnnotation(**fields), **direction)
            annotator.save()
        results = self.storage / "_data" / "a1" / "results" / "s1.json"
        results.parent.mkdir(parents=True, exist_ok=True)
        results.write_text(json.dumps({"annotation_language": "sv"}), encoding="utf-8")

    def restart(self) -> None:
        """The agent forgets everything it only kept in memory."""
        self.client = self._new_client()

    def _request(self, method: str, path: str = "", body: Optional[Dict[str, Any]] = None) -> Any:
        response = self.client.request(
            method, f"/annotations/a1/s1{path}", json=body, headers=self.headers
        )
        assert response.status_code in (200, 201), response.text
        return response.json()

    def listed(self) -> List[Dict[str, Any]]:
        pages = self._request("GET")["annotations"]
        return [entry for page in sorted(pages) for entry in pages[page]]

    def delete(self, entry: Dict[str, Any]) -> None:
        self._request("DELETE", f"/{entry['id']}")

    def create(self, body: Dict[str, Any]) -> Dict[str, Any]:
        created: Dict[str, Any] = self._request("POST", body=body)["annotation"]
        return created

    def edit(self, entry: Dict[str, Any], **body: Any) -> Dict[str, Any]:
        edited: Dict[str, Any] = self._request("PUT", f"/{entry['id']}", body)["annotation"]
        return edited

    def stored(self) -> List[Dict[str, Any]]:
        """The PDF keys of every comment, and its picture."""
        with fitz.open(str(self.path)) as doc:
            return [
                {
                    **{key: doc.xref_get_key(annot.xref, key)[1] for key in KEYS},
                    "picture": sha256(annot.get_pixmap(dpi=144).samples).hexdigest(),
                }
                for page in doc
                for annot in page.annots()
            ]


@pytest.fixture
def agent(agent_config_dir: Path, auth_headers: Dict[str, str], tmp_storage_path: Path) -> Agent:
    def new_client() -> Any:
        return TestClient(
            create_app(config_dir=agent_config_dir), base_url="http://127.0.0.1:61234"
        )

    return Agent(new_client, auth_headers, tmp_storage_path)


def _pdf_rect(rect: List[float], crop_left: float = 0, crop_top: float = 0) -> List[float]:
    left, top = crop_left, 792 - crop_top
    return [left + rect[0], top - rect[3], left + rect[2], top - rect[1]]


def undo_delete_markup(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The page's create request for a text box or stroke removed with the Delete key."""
    body: Dict[str, Any] = {
        "page_index": entry["page_index"],
        "content": entry["content"],
        "type": "textbox" if entry["type"] == "textbox" else "stroke",
        "color": "amber",
        "source": "HUMAN",
        "author_name": entry["grader_name"],
        "stroke_color_rgb": entry["stroke_color_rgb"],
    }
    if entry["type"] == "textbox":
        # Read from the box on the screen, so a fraction of a point off.
        body["rect"] = [edge + 0.4 for edge in _pdf_rect(entry["rect"])]
    else:
        body["points"] = entry["points"]
    return body


def undo_delete(
    entry: Dict[str, Any], *, knows_verdicts: bool = True, crop: Tuple[float, float] = (0, 0)
) -> Dict[str, Any]:
    """The page's create request for a comment it deleted; older pages send no verdict fields."""
    body: Dict[str, Any] = {
        "content": entry["content"],
        "type": entry["type"],
        "rect": _pdf_rect(entry["rect"], *crop),
        "color": "amber" if entry["color"] == "yellow" else entry["color"],
        "page_index": entry["page_index"],
        "source": entry["source"],
    }
    if entry["grader_name"]:
        body["author_name"] = entry["grader_name"]
    if entry["type"] == "Highlight":
        body["quads"] = [_pdf_rect(quad, *crop) for quad in entry["quads"]]
        body.update({key: entry.get(key) for key in ("anchor_text", "check_id", "stable_id")})
    if entry["is_verdict"] and knows_verdicts:
        body.update(is_verdict=True, check_id=entry["check_id"])
    return body


# --- the reported defect ----------------------------------------------------


@pytest.mark.parametrize("knows_verdicts", [True, False], ids=["page-1222", "older-page"])
def test_a_restored_verdict_still_belongs_to_its_task(agent: Agent, knows_verdicts: bool) -> None:
    agent.start(VERDICT)
    (verdict,) = agent.listed()
    agent.delete(verdict)

    restored = agent.create(undo_delete(verdict, knows_verdicts=knows_verdicts))
    edited = agent.edit(restored, content="6/6 p. Bra resonemang", source="HUMAN")

    for entry in (restored, edited, *agent.listed()):
        assert (entry["is_verdict"], entry["check_id"], entry["task_id"]) == (
            True,
            "Q1_SUMMARY",
            "Q1",
        )


@pytest.mark.parametrize("width", [612, 1191], ids=["A4", "A3"])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_restored_comment_is_the_same_comment(agent: Agent, kind: str, width: float) -> None:
    agent.start(KINDS[kind], width=width)
    before = agent.stored()
    (entry,) = agent.listed()
    agent.delete(entry)
    assert agent.stored() == []

    agent.create(undo_delete(entry))

    assert agent.stored() == before


@pytest.mark.parametrize("crop", [(0, 0, 612, 792), (20, 30, 560, 700)], ids=["whole", "cropped"])
@pytest.mark.parametrize("rotation", [90, 180, 270])
@pytest.mark.parametrize("kind", ["verdict", "highlight"])
def test_a_comment_on_a_turned_scan_comes_back_in_its_place(
    agent: Agent, kind: str, rotation: int, crop: Tuple[float, float, float, float]
) -> None:
    agent.start(KINDS[kind], rotation=rotation, crop=crop)
    before = agent.stored()
    (entry,) = agent.listed()
    agent.delete(entry)

    agent.create(undo_delete(entry, crop=crop[:2]))

    assert agent.stored() == before


def test_after_a_restart_lines_that_cannot_be_placed_are_refused(agent: Agent) -> None:
    crop = (20.0, 30.0, 560.0, 700.0)
    agent.start(HIGHLIGHT, rotation=90, crop=crop)
    (entry,) = agent.listed()
    agent.delete(entry)
    agent.restart()

    body = undo_delete(entry, crop=crop[:2])
    response = agent.client.post("/annotations/a1/s1", json=body, headers=agent.headers)

    assert response.status_code == 400
    assert agent.stored() == []


def test_an_edited_ai_comment_comes_back_as_the_teachers_edit(agent: Agent) -> None:
    """Its first author is still the AI, so the page can still offer the AI's own text."""
    agent.start(VERDICT)
    edited = agent.edit(agent.listed()[0], content="4/6 p. Bra", source="HUMAN")
    before = agent.stored()
    agent.delete(edited)

    restored = agent.create(undo_delete(edited))

    assert agent.stored() == before
    assert (restored["source"], restored["original_source"]) == ("HUMAN", "AI")


@pytest.mark.parametrize("restarted", [False, True], ids=["remembered", "after-a-restart"])
@pytest.mark.parametrize(
    "left_by_0_5_3",
    [
        {**VERDICT, "source": AnnotationSource.HUMAN, "original_source": AnnotationSource.AI},
        {**KINDS["teacher-note"], "grader_name": "Teacher"},
    ],
    ids=["edited-ai-comment", "english-label"],
)
def test_a_restored_comment_is_signed_in_the_exam_language(
    agent: Agent, left_by_0_5_3: Dict[str, Any], restarted: bool
) -> None:
    agent.start(left_by_0_5_3)
    (entry,) = agent.listed()
    assert entry["grader_name"] in ("AEMS", "Teacher")
    agent.delete(entry)
    if restarted:
        agent.restart()

    assert agent.create(undo_delete(entry))["grader_name"] == "Lärare"
    assert agent.stored()[0]["T"] == "Lärare"


# --- the sibling steps of the page's history --------------------------------

TEXTBOX: Dict[str, Any] = {
    "kind": AnnotationType.TEXTBOX,
    "comment": "τₘₐₓ är för stor",
    "stroke_color_rgb": [200, 0, 0],
    "color": AnnotationColor.RED,
}
STROKE: Dict[str, Any] = {
    "kind": AnnotationType.DRAWING,
    "drawing_style": "highlighter",
    "points": [[60.0, 600.0], [90.0, 610.0], [120.0, 600.0]],
    "stroke_width": 9.0,
    "stroke_opacity": 0.4,
    "stroke_color_rgb": [0, 0, 200],
    "color": AnnotationColor.AMBER,
}


@pytest.mark.parametrize(
    "markup",
    [{**TEACHER, **TEXTBOX}, {**TEXTBOX, "check_id": "FEEDBACK_BOX"}, {**TEACHER, **STROKE}],
    ids=["textbox", "ai-textbox", "stroke"],
)
def test_a_restored_markup_is_the_same_markup(agent: Agent, markup: Dict[str, Any]) -> None:
    agent.start(markup)
    before = agent.stored()
    (entry,) = agent.listed()
    agent.delete(entry)

    agent.create(undo_delete_markup(entry))

    assert agent.stored() == before


@pytest.mark.parametrize("direction", [0, 90], ids=["as-the-page", "upright"])
@pytest.mark.parametrize("text", ["Se nästa sida", "Q1 (5 p)\n" + "Bra resonemang. " * 20])
def test_a_text_box_on_a_turned_scan_keeps_its_direction(
    agent: Agent, direction: int, text: str
) -> None:
    agent.start({**TEACHER, **TEXTBOX, "comment": text, "textbox_rotation": direction}, rotation=90)
    before = agent.stored()
    (entry,) = agent.listed()
    agent.delete(entry)

    agent.create(undo_delete_markup(entry))

    assert agent.stored() == before


def test_a_deleted_comment_can_be_undone_and_redone_again(agent: Agent) -> None:
    agent.start(VERDICT)
    before = agent.stored()
    for _ in range(3):
        (entry,) = agent.listed()
        agent.delete(entry)
        agent.create(undo_delete(entry))
        assert agent.stored() == before


def test_two_comments_with_the_same_text_come_back_as_themselves(agent: Agent) -> None:
    note = {"kind": AnnotationType.TEXT, "comment": "Rätt.", "color": AnnotationColor.GREEN}
    agent.start(
        {**note, "check_id": "Q1-01", "bbox": BBox(x0=60, y0=100, x1=80, y1=120)},
        {**note, "check_id": "Q2-01", "bbox": BBox(x0=60, y0=300, x1=80, y1=320)},
    )
    first, second = agent.listed()
    agent.delete(first)
    agent.delete(second)

    assert agent.create(undo_delete(first))["check_id"] == "Q1-01"
    assert agent.create(undo_delete(second))["check_id"] == "Q2-01"


def test_the_teacher_can_write_between_the_delete_and_the_undo(agent: Agent) -> None:
    """The new note takes the free PDF name of the deleted one; both must stay unique."""
    agent.start(VERDICT)
    (verdict,) = agent.listed()
    agent.delete(verdict)
    agent.create({"page_index": 0, "content": "Se nästa sida", "type": "text"})

    restored = agent.create(undo_delete(verdict))

    assert (restored["stable_id"], restored["task_id"]) == (verdict["stable_id"], "Q1")
    note, back = agent.stored()
    assert note["NM"] != back["NM"]


def test_two_comments_in_one_place_come_back_last_deleted_first(agent: Agent) -> None:
    note = {"kind": AnnotationType.TEXT, "comment": "Rätt.", "color": AnnotationColor.GREEN}
    agent.start(
        {**note, "check_id": "Q1-01", "bbox": BBox(x0=60, y0=100, x1=80, y1=120)},
        {**note, "check_id": "Q2-01", "bbox": BBox(x0=60, y0=103, x1=80, y1=123)},
    )
    before = agent.stored()
    first, second = agent.listed()
    agent.delete(first)
    agent.delete(second)

    assert agent.create(undo_delete(second))["check_id"] == "Q2-01"
    assert agent.create(undo_delete(first))["check_id"] == "Q1-01"
    assert agent.stored() == before[::-1]


def test_two_strokes_come_back_as_themselves(agent: Agent) -> None:
    lower = [[x, y - 200] for x, y in STROKE["points"]]
    agent.start({**TEACHER, **STROKE}, {**TEACHER, **STROKE, "points": lower})
    first, second = agent.listed()
    agent.delete(first)
    agent.delete(second)

    assert agent.create(undo_delete_markup(first))["stable_id"] == first["stable_id"]
    assert agent.create(undo_delete_markup(second))["stable_id"] == second["stable_id"]


# --- a new comment is never taken for a deleted one -------------------------


@pytest.mark.parametrize(
    "difference",
    [
        {"author_name": None},  # written by the teacher: the page names no author
        {"content": "5/6 p. Bra"},
        {"page_index": 1},
        {"rect": [200, 600, 220, 620]},
        {"type": "underline"},
    ],
    ids=["author", "text", "page", "place", "kind"],
)
def test_a_new_comment_is_not_the_deleted_one(agent: Agent, difference: Dict[str, Any]) -> None:
    agent.start(VERDICT)
    (verdict,) = agent.listed()
    agent.delete(verdict)
    body = {**undo_delete(verdict, knows_verdicts=False), "source": "HUMAN", **difference}

    created = agent.create(body)

    assert created["stable_id"] != verdict["stable_id"]
    assert (created["is_verdict"], created["check_id"]) == (False, None)
    assert agent.stored()[0]["CreationDate"] > "D:20260102"


def test_a_comment_deleted_for_one_student_is_not_given_to_another(agent: Agent) -> None:
    agent.start(VERDICT)
    (verdict,) = agent.listed()
    agent.delete(verdict)
    other = agent.storage / "a1" / "s2" / agent.path.name
    other.parent.mkdir(parents=True)
    other.write_bytes(agent.path.read_bytes())

    body = undo_delete(verdict)
    response = agent.client.post("/annotations/a1/s2", json=body, headers=agent.headers)

    assert response.json()["annotation"]["stable_id"] != verdict["stable_id"]


def test_a_deleted_comment_comes_back_once(agent: Agent) -> None:
    agent.start(VERDICT)
    (verdict,) = agent.listed()
    agent.delete(verdict)

    first = agent.create(undo_delete(verdict))
    second = agent.create(undo_delete(verdict))

    assert first["stable_id"] == verdict["stable_id"] != second["stable_id"]


def test_a_comment_that_is_already_back_is_not_doubled_under_its_id(agent: Agent) -> None:
    """The PDF was painted again between the delete and the undo."""
    agent.start(VERDICT)
    painted = agent.path.read_bytes()
    (verdict,) = agent.listed()
    agent.delete(verdict)
    agent.path.write_bytes(painted)

    created = agent.create(undo_delete(verdict))

    assert created["stable_id"] != verdict["stable_id"]
    assert len(agent.listed()) == 2


# --- the agent was restarted: only the page knows the comment ---------------


def test_after_a_restart_the_page_gives_the_verdict_its_task(agent: Agent) -> None:
    agent.start(VERDICT)
    (verdict,) = agent.listed()
    agent.delete(verdict)
    agent.restart()

    restored = agent.create(undo_delete(verdict))

    assert (restored["is_verdict"], restored["task_id"]) == (True, "Q1")
    assert restored["check_id"] == "Q1_SUMMARY"


def test_after_a_restart_a_highlight_keeps_its_lines_and_its_words(agent: Agent) -> None:
    agent.start(HIGHLIGHT)
    (highlight,) = agent.listed()
    agent.delete(highlight)
    agent.restart()

    restored = agent.create(undo_delete(highlight))

    assert restored["quads"] == highlight["quads"]
    assert (restored["anchor_text"], restored["check_id"]) == ("fel | tecken", "Q1-02")


def test_a_highlight_can_be_created_from_its_lines_alone(agent: Agent) -> None:
    agent.start(HIGHLIGHT)
    (highlight,) = agent.listed()
    body = undo_delete(highlight)
    del body["rect"]
    assert agent.create(body)["quads"] == highlight["quads"]


@pytest.mark.parametrize(
    "field",
    [
        {"check_id": 7},
        {"check_id": "Q1_SUMMARY|V"},
        {"check_id": "Q" * 501},
        {"quads": []},
        {"quads": [[1, 2, 3]]},
        {"quads": [[1, 2, 3, "x"]]},
        {"quads": [[1, 2, 3, "nan"]]},
        {"anchor_text": 7},
        {"type": "text", "quads": [[60, 600, 90, 610]]},
        {"type": "text", "anchor_text": "ord"},
    ],
    ids=["number", "separator", "long", "no-lines", "short-line", "text-in-line", "nan-in-line"]
    + ["words", "note", "note-words"],
)  # fmt: skip
def test_a_malformed_link_or_anchor_is_refused(agent: Agent, field: Dict[str, Any]) -> None:
    agent.start(VERDICT)
    before = agent.stored()
    body = {"page_index": 0, "content": "Bra", "type": "highlight", **field}
    response = agent.client.post("/annotations/a1/s1", json=body, headers=agent.headers)
    assert response.status_code == 400
    assert agent.stored() == before


@pytest.mark.parametrize(
    "field",
    [
        {"drawing_style": "brush"},
        {"points": [[60, 600]]},
        {"points": None},
        {"stroke_width": 0},
        {"stroke_opacity": 1.5},
        {"type": "stroke", "drawing_style": None},
        {"type": "textbox"},
    ],
    ids=[
        "style",
        "one-point",
        "no-points",
        "width",
        "opacity",
        "stroke-after-a-restart",
        "box-without-place",
    ],
)
def test_a_malformed_drawing_or_box_is_refused(agent: Agent, field: Dict[str, Any]) -> None:
    agent.start()
    points = [[60, 600], [90, 610]]
    body = {"page_index": 0, "type": "drawing", "drawing_style": "pen", "points": points, **field}
    response = agent.client.post("/annotations/a1/s1", json=body, headers=agent.headers)
    assert response.status_code == 400
    assert agent.stored() == []
