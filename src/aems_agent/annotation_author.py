# SPDX-License-Identifier: AGPL-3.0-or-later

"""The author shown on a teacher's PDF comment, in the exam's feedback language.

The student sees a PDF annotation's author in the viewer's popup, so it must not
be English on a non-English exam. The agent has no teacher name of its own; it
signs with a neutral label in the language recorded in the stored results JSON.
When no supported language is recorded the comment stays unsigned: no guess.
"""

import json
import logging
from pathlib import Path
from typing import Dict, Optional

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
    every comment with it. ``None`` when there is neither a name nor a supported
    language.
    """
    name = (name or "").strip()
    label = AUTHOR_LABELS.get((language or "").strip().lower().replace("_", "-").split("-")[0])
    if label and name in ("", ENGLISH_LABEL):
        return label
    return name or None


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
