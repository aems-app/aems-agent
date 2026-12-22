# SPDX-License-Identifier: AGPL-3.0-or-later

"""The author shown on a teacher's PDF comment, in the exam's feedback language.

The student sees a PDF annotation's author in the viewer's popup, so it must not
be English on a non-English exam. The agent has no teacher name of its own; it
signs with a neutral label in the language recorded in the stored results JSON.
When no supported language is recorded the comment stays unsigned: no guess.

An AI comment is signed "AEMS" until the teacher changes it. Then it is the teacher's, as AEMS
signs it on the server (``edited_annotation_author.py`` there); when the AI's text returns, so
does "AEMS".
"""

import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from aems_pdf_annotator.core import AI_MARKER_AUTHOR, _decode_subject_metadata

logger = logging.getLogger(__name__)

ENGLISH_LABEL = "Teacher"

# The same labels AEMS writes (``annotation_author_fallback`` in its grading catalog).
AUTHOR_LABELS: Dict[str, str] = {
    "en": ENGLISH_LABEL,
    "sv": "Lärare",
    "de": "Lehrkraft",
    "fr": "Enseignant",
    "es": "Docente",
    "zh": "教师",
    "ja": "教員",
}


def resolve_annotation_author(name: Optional[str], language: Optional[str]) -> Optional[str]:
    """``name``, or the neutral label in ``language`` when there is no name.

    "Teacher" counts as no name once the language is known: earlier agents signed
    every comment with it. So does "AEMS", which is never a teacher's name. ``None`` when
    there is neither a name nor a supported language.
    """
    name = (name or "").strip()
    label = AUTHOR_LABELS.get((language or "").strip().lower().replace("_", "-").split("-")[0])
    if label and name in ("", ENGLISH_LABEL, AI_MARKER_AUTHOR):
        return label
    return name or None


def sign_changed_comment(annotator: Any, page_index: int, xref: int, author: Optional[str]) -> None:
    """Sign the stored comment ``xref`` with ``author`` when it still has a signature that is
    not the teacher's, and an AI comment with "AEMS".

    The annotator package itself keeps "AEMS" on every comment the AI created, so this runs
    after its write. A teacher's name is kept, and without an ``author`` nothing changes.
    """
    page = annotator.doc[page_index]  # an annotation is only usable while its page is held
    annotation = page.load_annot(xref)
    title = annotation.info["title"]
    source = _decode_subject_metadata(annotation.info["subject"])["source"]
    if source == "AI":
        author = AI_MARKER_AUTHOR
    elif source is None or title not in (AI_MARKER_AUTHOR, ENGLISH_LABEL):
        return
    if author and author != title:
        annotation.set_info(title=author)


def stored_feedback_language(results_path: Path) -> Optional[str]:
    """The ``annotation_language`` of a stored results JSON, or ``None``.

    Never raises: a missing or damaged results file must not block a comment.
    """
    try:
        results = json.loads(results_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("Could not read the feedback language from stored results: %s", exc)
        return None
    language = results.get("annotation_language") if isinstance(results, dict) else None
    return language if isinstance(language, str) else None
