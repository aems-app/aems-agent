# SPDX-License-Identifier: AGPL-3.0-or-later

"""What a deleted comment was, so that undoing the delete brings back the same comment.

The browser undoes a delete by creating the comment again from what its page knows: text,
place, colour and author. The rest of the comment is only in the PDF: the task it belongs to,
its first author, icon, dates and, for a stroke, the pen. The agent therefore keeps the PDF's
own values of the comments it deleted. It keeps them in memory only: after a restart a
restored comment has what the page sends.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from aems_pdf_annotator._fitz import fitz

# How the comment looks; its appearance is drawn from these.
_LOOK = ("Rect", "QuadPoints", "InkList", "C", "CA", "BS", "Border", "Name")
# Who wrote it and when, and its task, source, first author and anchor (all in /Subj).
_IDENTITY = ("T", "Subj", "CreationDate", "M", "F")
# The page reads a text box's place from the screen, so it comes back a little rounded.
_SAME_PLACE_PT = 5.0


@dataclass(frozen=True)
class DeletedAnnotation:
    """One deleted comment: as the agent lists it, and its (type, value) per key in the PDF."""

    entry: Dict[str, Any]
    values: Dict[str, Tuple[str, str]]

    @classmethod
    def read(cls, annotator: Any, entry: Dict[str, Any]) -> DeletedAnnotation:
        """The comment ``entry`` of the open PDF, before it is deleted."""
        keys = (*_LOOK, *_IDENTITY, "NM")
        return cls(entry, {key: annotator.doc.xref_get_key(entry["xref"], key) for key in keys})

    def is_described_by(
        self,
        *,
        page_index: int,
        kind: str,
        content: str,
        author: str,
        rect: Optional[List[float]],
        points: Optional[List[List[float]]],
    ) -> bool:
        """Whether a create request is the undo of this delete.

        The page names an author only when it creates a deleted comment again, so a new
        comment with the same words is never taken for the old one.
        """
        entry = self.entry
        if (page_index, kind, content, author) != (
            entry["page_index"],
            str(entry["type"]).lower(),
            str(entry.get("content") or "").strip(),
            str(entry.get("grader_name") or "").strip(),
        ):
            return False
        if points is not None:
            return _same_place(sum(points, []), sum(entry.get("points") or [], []))
        return rect is None or _same_place(rect, entry["rect"])

    def is_in(self, annotator: Any) -> bool:
        """Whether the open PDF already has this comment, for example after a new painting."""
        return bool(self.entry["has_explicit_stable_id"]) and any(
            other["has_explicit_stable_id"] and other["stable_id"] == self.entry["stable_id"]
            for page_index in range(annotator.doc.page_count)
            for other in annotator.get_annotations_on_page(page_index)
        )

    def give_back(self, annotator: Any, xref: int) -> None:
        """Make the new annotation ``xref`` of the same kind this comment again."""
        page = annotator.doc[self.entry["page_index"]]
        if self.entry["type"] != "textbox":  # its look follows from its text, box and colour
            self._write(annotator, xref, _LOOK)
            page.load_annot(xref).update()
        self._write(annotator, xref, _IDENTITY)
        if all(annot.info["id"] != self.values["NM"][1] for annot in page.annots()):
            self._write(annotator, xref, ("NM",))

    def _write(self, annotator: Any, xref: int, keys: Tuple[str, ...]) -> None:
        for key in keys:
            kind, value = self.values[key]
            annotator.doc.xref_set_key(
                xref, key, fitz.get_pdf_str(value) if kind == "string" else value
            )


def _same_place(one: List[float], other: List[float]) -> bool:
    return len(one) == len(other) and all(
        abs(a - b) <= _SAME_PLACE_PT for a, b in zip(one, other, strict=True)
    )


class DeletedAnnotations:
    """The latest deleted comments of all PDFs. The page can undo its last 50 steps."""

    def __init__(self, limit: int = 1000) -> None:
        self._latest: Deque[Tuple[Path, DeletedAnnotation]] = deque(maxlen=limit)

    def remember(self, pdf_path: Path, deleted: DeletedAnnotation) -> None:
        self._latest.append((pdf_path, deleted))

    def find(self, pdf_path: Path, **request: Any) -> Optional[DeletedAnnotation]:
        """The comment a create request describes, the last deleted one first."""
        for path, deleted in reversed(self._latest):
            if path == pdf_path and deleted.is_described_by(**request):
                return deleted
        return None

    def forget(self, pdf_path: Path, deleted: DeletedAnnotation) -> None:
        self._latest.remove((pdf_path, deleted))
