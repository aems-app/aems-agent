# SPDX-License-Identifier: AGPL-3.0-or-later

"""Annotation CRUD operations for the AEMS local agent.

Wraps the shared ``aems_pdf_annotator`` package with input validation,
response serialization, and file-version tracking that matches the server's
JSON shapes consumed by the browser review UI.
"""

import logging
import math
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

from aems_pdf_annotator.geometry import pdf_rect_to_native
from aems_pdf_annotator.core import textbox_content_error
from aems_pdf_annotator import (
    PDFAnnotator,
    PDFAnnotation,
    BBox,
    AnnotationType,
    AnnotationColor,
    AnnotationSource,
)

from .annotation_author import resolve_annotation_author, sign_changed_comment
from .deleted_annotations import DeletedAnnotation, DeletedAnnotations

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_COMMENT_LENGTH = 10_240
MAX_IDENTIFIER_LENGTH = 500

# PDF annotation type names that must not be mistaken for stable IDs.
_ANNOTATION_TYPE_NAMES = {
    "Text",
    "Note",
    "Highlight",
    "Underline",
    "Squiggly",
    "StrikeOut",
    "FreeText",
    "Square",
    "Circle",
    "Line",
    "Polygon",
    "PolyLine",
    "Stamp",
    "Caret",
    "Ink",
    "Popup",
    "FileAttachment",
    "Sound",
}

_VALID_COLORS = {"red", "amber", "green", "yellow"}

_COLOR_MAP: Dict[str, AnnotationColor] = {
    "red": AnnotationColor.RED,
    "critical": AnnotationColor.RED,
    "amber": AnnotationColor.AMBER,
    "yellow": AnnotationColor.AMBER,
    "green": AnnotationColor.GREEN,
    "low": AnnotationColor.GREEN,
}

_KIND_MAP: Dict[str, AnnotationType] = {
    "text": AnnotationType.TEXT,
    "highlight": AnnotationType.HIGHLIGHT,
    "squiggly": AnnotationType.SQUIGGLY,
    "underline": AnnotationType.UNDERLINE,
    "strikeout": AnnotationType.STRIKEOUT,
    "textbox": AnnotationType.TEXTBOX,
    "drawing": AnnotationType.DRAWING,
}

# The page undoes the delete of a pen stroke with this name.
_KIND_ALIASES = {"stroke": "drawing"}

_IDENTIFIER_RE = re.compile(r"^[a-zA-Z0-9:|\-_]+$")


# ---------------------------------------------------------------------------
# Coordinate helpers
# ---------------------------------------------------------------------------


def _pdf_rect_to_pymupdf(rect: List[float], page_height: float) -> List[float]:
    """Convert a PDF rect (bottom-left origin) to PyMuPDF rect (top-left origin).

    The browser sends coordinates in PDF space.  ``PDFAnnotator.add_annotation``
    expects BBox values in PyMuPDF space for rect-based annotations (highlight,
    underline, etc.).  ``update_annotation`` converts internally, so this helper
    is only needed for the *add* path.
    """
    x0, y0_pdf, x1, y1_pdf = rect
    # In PDF: y0 < y1 (bottom < top).  In PyMuPDF: y0 < y1 (top < bottom).
    y0_mu = page_height - y1_pdf
    y1_mu = page_height - y0_pdf
    return [x0, y0_mu, x1, y1_mu]


def _pdf_quad_to_pymupdf(quad: List[float], page: Any) -> List[float]:
    """Map a text-anchored highlight quad from raw PDF user space into PyMuPDF page
    space, honouring the page CropBox origin AND rotation via
    ``page.transformation_matrix``.

    The browser persists quads in unrotated MediaBox-origin PDF space (pdf.js
    ``item.transform``). A plain ``page_height`` flip (``_pdf_rect_to_pymupdf``) is
    correct only when CropBox origin is (0,0) and rotation is 0; on a CropBox-offset
    or rotated page it mis-places the highlight. On a normal page
    ``transformation_matrix`` equals ``Matrix(1, 0, 0, -1, 0, page_height)`` exactly
    — a strict no-op for the zero-CropBox/unrotated exam corpus. Mirrors the AEMS
    canvas/offline annotation handlers.
    """
    import fitz

    r = fitz.Rect(float(quad[0]), float(quad[1]), float(quad[2]), float(quad[3]))
    r = r * page.transformation_matrix
    r.normalize()
    return [r.x0, r.y0, r.x1, r.y1]


def _page_quad_geometry_supported(page: Any) -> bool:
    """False only for a page that is BOTH rotated AND has a CropBox origin that
    differs from its MediaBox — the one geometry ``transformation_matrix`` cannot
    place exactly (rare, absent from the exam corpus). Extend/shorten persistence is
    rejected there rather than writing a mis-placed highlight."""
    try:
        if not page.rotation:
            return True
        cb = page.cropbox
        mb = page.mediabox
        return bool(abs(cb.x0 - mb.x0) <= 0.5 and abs(cb.y0 - mb.y0) <= 0.5)
    except Exception:
        return True


def _quads_to_native(quads: List[List[float]], page: Any) -> List[List[float]]:
    """Per-line highlight rects from PDF user space to page space.

    Raises ``ValueError`` on the one geometry the transform cannot place exactly, rather
    than writing a mis-located highlight.
    """
    if not _page_quad_geometry_supported(page):
        raise ValueError(
            "extend/shorten is not supported on pages that are both rotated and cropped"
        )
    return [_pdf_quad_to_pymupdf(quad, page) for quad in quads]


# ---------------------------------------------------------------------------
# File-level lock manager
# ---------------------------------------------------------------------------

_pdf_locks: Dict[str, threading.Lock] = {}
_pdf_locks_guard = threading.Lock()


def _get_pdf_lock(pdf_path: Path) -> threading.Lock:
    """Return a per-path lock for serializing PDF mutations."""
    key = str(pdf_path)
    with _pdf_locks_guard:
        if key not in _pdf_locks:
            _pdf_locks[key] = threading.Lock()
        return _pdf_locks[key]


# ---------------------------------------------------------------------------
# Identifier parsing
# ---------------------------------------------------------------------------


def _is_annotation_type_name(value: Optional[str]) -> bool:
    """Check if a value is a PDF annotation type name (not a valid stable ID)."""
    if not value:
        return False
    return str(value).strip() in _ANNOTATION_TYPE_NAMES


def resolve_annotation_identifier(identifier: str) -> Tuple[Optional[int], Optional[str]]:
    """Return ``(xref, stable_id)`` derived from *identifier*.

    Handles UUID strings, plain xref integers, composite
    ``xref:N|id:uuid`` format, and legacy ``Note:N`` format.
    """
    if not identifier:
        return None, None

    if len(str(identifier)) > MAX_IDENTIFIER_LENGTH:
        logger.warning("Annotation identifier exceeds max length: %d", len(str(identifier)))
        return None, None

    try:
        identifier_str = unquote(str(identifier)).strip()
    except Exception:
        identifier_str = str(identifier).strip()

    if not identifier_str:
        return None, None

    # Validate allowed characters
    if not _IDENTIFIER_RE.match(identifier_str):
        logger.warning("Annotation identifier contains invalid characters")
        return None, None

    xref: Optional[int] = None
    stable_id: Optional[str] = None

    # Handle composite formats
    if "xref:" in identifier_str or "id:" in identifier_str or "|" in identifier_str:
        parts = identifier_str.split("|")
        for part in parts:
            part = part.strip()
            if not part:
                continue
            if part.startswith("xref:"):
                try:
                    xref_value = part.split(":", 1)[1]
                    if xref_value:
                        xref = int(xref_value)
                except (ValueError, TypeError):
                    continue
            elif part.startswith("id:"):
                stable_value = part.split(":", 1)[1]
                if stable_value:
                    stable_id = stable_value
            else:
                if xref is None:
                    try:
                        xref = int(part)
                        continue
                    except (ValueError, TypeError):
                        pass
                if stable_id is None:
                    stable_id = part

        if stable_id:
            if _is_annotation_type_name(stable_id):
                stable_id = None

        return xref, stable_id

    # Handle "Note:1" format
    if ":" in identifier_str and not identifier_str.startswith(("xref:", "id:")):
        return None, identifier_str

    # Try pure numeric as xref
    try:
        xref = int(identifier_str)
        return xref, None
    except (TypeError, ValueError):
        return None, identifier_str


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def serialize_annotation_entry(
    annotation: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Convert an annotation dict (from ``get_annotations_on_page``) to the
    JSON shape expected by the browser.

    The shared package already returns dicts with ``stable_id``, ``xref``,
    ``source``, etc.  This function normalises a few fields and adds derived
    ones (``can_revert_to_ai``, ``id``).

    Important: ``get_annotations_on_page`` already exposes ``rect`` in the
    same PyMuPDF top-left coordinate space used by the browser annotator's
    overlay/rendering code. Preserve that contract here so local-agent review
    matches server/offline review behaviour.
    """
    if not annotation:
        return None

    serialized: Dict[str, Any] = dict(annotation)

    # Ensure rect is a list
    rect = serialized.get("rect")
    if rect and isinstance(rect, tuple):
        serialized["rect"] = list(rect)

    # Resolve stable_id / id
    stable_id = serialized.get("stable_id")
    xref = serialized.get("xref")

    preferred_id = stable_id
    if not preferred_id:
        if xref is not None:
            preferred_id = str(xref)
    serialized["stable_id"] = stable_id if stable_id else None
    serialized["id"] = (
        _scoped_identifier(stable_id, xref)
        if serialized.get("has_explicit_stable_id") is False
        else preferred_id
    )

    # Source tracking
    source = serialized.get("source") or "AI"
    original_source = serialized.get("original_source")
    serialized["source"] = source
    serialized["original_source"] = original_source
    serialized["can_revert_to_ai"] = source == "HUMAN" and original_source == "AI"

    # Verdict flag
    serialized["is_verdict"] = bool(serialized.get("is_verdict", False))

    return serialized


def _scoped_identifier(stable_id: Optional[str], xref: Optional[int]) -> Optional[str]:
    """Keep the object scope alongside its canonical identity."""
    if stable_id and re.fullmatch(r"[A-Za-z0-9:_-]+", stable_id) is None:
        stable_id = None
    if xref is not None:
        return f"xref:{xref}|id:{stable_id}" if stable_id else f"xref:{xref}"
    if stable_id:
        return (
            f"id:{stable_id}"
            if stable_id.isdigit() or stable_id.startswith(("id:", "xref:"))
            else stable_id
        )
    return None


def select_annotation_entry(
    annotations: List[Dict[str, Any]],
    stable_id: Optional[str],
    xref: Optional[int],
) -> Optional[Dict[str, Any]]:
    """Select one canonical entry, requiring a supplied object scope to match."""

    def identity(entry: Dict[str, Any]) -> Optional[str]:
        raw = entry.get("stable_id")
        if raw is not None:
            return str(raw)
        value = entry.get("id") or entry.get("name")
        if value is None:
            return None
        token = str(value)
        if entry.get("id") and token.startswith("id:"):
            return token[3:]
        return (
            token.partition("|id:")[2] if token.startswith("xref:") and "|id:" in token else token
        )

    matches = [entry for entry in annotations if not stable_id or identity(entry) == stable_id]
    if xref is not None:
        matches = [entry for entry in matches if entry.get("xref") == xref]
    return matches[0] if len(matches) == 1 else None


# ---------------------------------------------------------------------------
# Version token
# ---------------------------------------------------------------------------


def build_version_token(pdf_path: Path) -> str:
    """Build a file version token from ``st_mtime_ns`` and ``st_size``."""
    stat = pdf_path.stat()
    return f"{stat.st_mtime_ns}:{stat.st_size}"


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _validate_page_index(page_index: Any, page_count: int) -> int:
    """Validate and return *page_index* as a non-negative int within range."""
    if page_index is None:
        raise ValueError("page_index is required")
    if not isinstance(page_index, int) or page_index < 0:
        raise ValueError("page_index must be a non-negative integer")
    if page_index >= page_count:
        raise ValueError(f"page_index {page_index} out of range (PDF has {page_count} pages)")
    return page_index


def _validate_rect(rect: Any) -> List[float]:
    """Validate a rect payload and return as a list of 4 floats."""
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        raise ValueError("rect must be [x0, y0, x1, y1]")
    values = [float(v) for v in rect]
    if any(not math.isfinite(v) for v in values):
        raise ValueError("rect values must be finite")
    if any(v < 0 for v in values):
        raise ValueError("rect values must be non-negative")
    if values[0] >= values[2] or values[1] >= values[3]:
        raise ValueError("rect requires x0 < x1 and y0 < y1")
    return values


def _validate_content(content: Any) -> str:
    """Validate and return content string."""
    if not isinstance(content, str):
        raise ValueError("content must be a string")
    content_error = textbox_content_error(content)
    if content_error:
        raise ValueError(content_error)
    if len(content) > MAX_COMMENT_LENGTH:
        raise ValueError(f"content exceeds maximum length of {MAX_COMMENT_LENGTH} characters")
    return content


def _validate_color(color_name: str) -> AnnotationColor:
    """Validate color name and return the enum."""
    normalized = color_name.strip().lower()
    if normalized not in _COLOR_MAP:
        raise ValueError(f"color must be one of: {', '.join(sorted(_VALID_COLORS))}")
    return _COLOR_MAP[normalized]


def _validate_kind(kind_name: str) -> AnnotationType:
    """Validate annotation kind and return the enum."""
    normalized = kind_name.strip().lower()
    normalized = _KIND_ALIASES.get(normalized, normalized)
    if normalized not in _KIND_MAP:
        raise ValueError(f"type must be one of: {', '.join(sorted(_KIND_MAP))}")
    return _KIND_MAP[normalized]


def _validate_points(points: Any) -> List[List[float]]:
    """Validate drawing points."""
    if not isinstance(points, list) or len(points) < 2:
        raise ValueError("points must be a list with at least 2 [x, y] pairs")
    for pt in points:
        if not isinstance(pt, list) or len(pt) != 2:
            raise ValueError("Each point must be [x, y]")
        if not all(isinstance(v, (int, float)) for v in pt):
            raise ValueError("Point coordinates must be numbers")
    return [[float(p[0]), float(p[1])] for p in points]


def _validate_drawing(
    drawing_style: Any, points: Optional[List[List[float]]], stroke_width: Any, stroke_opacity: Any
) -> None:
    """Validate the fields a new pen stroke needs."""
    if drawing_style not in ("pen", "highlighter"):
        raise ValueError("drawing_style required for drawing type")
    if not points or len(points) < 2:
        raise ValueError("points required with at least 2 points")
    if stroke_width is not None and (
        not isinstance(stroke_width, (int, float)) or stroke_width <= 0
    ):
        raise ValueError("stroke_width must be a positive number")
    if stroke_opacity is not None and (
        not isinstance(stroke_opacity, (int, float)) or not (0 <= stroke_opacity <= 1)
    ):
        raise ValueError("stroke_opacity must be 0.0-1.0")


def _validate_quads(quads: Any) -> List[List[float]]:
    """Validate the per-line rects of a highlight."""
    if not isinstance(quads, list) or not quads:
        raise ValueError("quads must be a non-empty list of [x0, y0, x1, y1]")
    if any(not isinstance(quad, (list, tuple)) or len(quad) != 4 for quad in quads):
        raise ValueError("each quad must be [x0, y0, x1, y1]")
    try:
        values = [[float(v) for v in quad] for quad in quads]
    except (TypeError, ValueError):
        raise ValueError("quad values must be numbers")
    if any(not math.isfinite(v) for quad in values for v in quad):
        raise ValueError("quad values must be finite")
    return values


def _parse_anchor(payload: Dict[str, Any]) -> Tuple[Optional[List[List[float]]], Optional[str]]:
    """The lines (``quads``) and the words (``anchor_text``) a highlight marks."""
    quads = None if payload.get("quads") is None else _validate_quads(payload["quads"])
    anchor_text = payload.get("anchor_text")
    if anchor_text is not None and not isinstance(anchor_text, str):
        raise ValueError("anchor_text must be a string")
    return quads, anchor_text


def _validate_check_id(check_id: Any) -> Optional[str]:
    """Validate the check a comment belongs to; a verdict's check names its task."""
    if check_id is None or check_id == "":
        return None
    if not isinstance(check_id, str) or len(check_id) > MAX_IDENTIFIER_LENGTH:
        raise ValueError("check_id must be a string of at most 500 characters")
    if "|" in check_id:  # separates the fields a comment stores
        raise ValueError("check_id must not contain '|'")
    return check_id


def _validate_stroke_color_rgb(value: Any) -> List[int]:
    """Validate RGB stroke color."""
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError("stroke_color_rgb must be a list of 3 integers")
    if any(not isinstance(c, int) for c in value):
        raise ValueError("stroke_color_rgb values must be integers")
    if any(c < 0 or c > 255 for c in value):
        raise ValueError("stroke_color_rgb values must be between 0 and 255")
    return value


def _validate_annotation_id(annotation_id: str) -> str:
    """Validate annotation identifier format."""
    if not annotation_id:
        raise ValueError("annotation_id is required")
    if len(annotation_id) > MAX_IDENTIFIER_LENGTH:
        raise ValueError("annotation_id exceeds maximum length")
    if not _IDENTIFIER_RE.match(annotation_id):
        raise ValueError("annotation_id contains invalid characters")
    return annotation_id


def _parse_bool_field(payload: Dict[str, Any], field_name: str) -> Optional[bool]:
    """Parse an optional boolean field from payload."""
    if field_name not in payload:
        return None
    value = payload[field_name]
    if isinstance(value, bool):
        return value
    raise ValueError(f"{field_name} must be a boolean")


# ---------------------------------------------------------------------------
# Core CRUD operations
# ---------------------------------------------------------------------------


def list_annotations(pdf_path: Path) -> Dict[str, Any]:
    """List all annotations in the PDF, grouped by page index."""
    annotations_by_page: Dict[str, List[Dict[str, Any]]] = {}

    with PDFAnnotator(pdf_path) as annotator:
        if annotator.doc:
            for page_idx in range(annotator.doc.page_count):
                page_annotations = annotator.get_annotations_on_page(page_idx)
                if page_annotations:
                    raw = [serialize_annotation_entry(ann) for ann in page_annotations]
                    # Filter out None entries
                    serialized: list[Dict[str, Any]] = [s for s in raw if s is not None]
                    if serialized:
                        annotations_by_page[str(page_idx)] = serialized

    return {"success": True, "annotations": annotations_by_page}


def get_version(pdf_path: Path) -> Dict[str, Any]:
    """Return a version token for the PDF file."""
    version = build_version_token(pdf_path)
    return {"success": True, "version": version}


def add_annotation(
    pdf_path: Path,
    payload: Dict[str, Any],
    *,
    language: Optional[str] = None,
    deleted: Optional[DeletedAnnotations] = None,
) -> Dict[str, Any]:
    """Add a new annotation to the PDF, or bring back a deleted one.

    ``language`` is the exam's feedback language; a comment sent without a
    ``grader_name`` is signed with the neutral teacher label in it. A request that
    describes one of the ``deleted`` comments is the undo of that delete and gives
    back the same comment.

    Raises ``ValueError`` on invalid input.
    """
    # --- Validate required fields ---
    with PDFAnnotator(pdf_path) as probe:
        page_count = probe.doc.page_count if probe.doc else 0

    if "page_index" not in payload:
        raise ValueError("page_index is required")
    page_index = _validate_page_index(payload["page_index"], page_count)

    # Content
    content = (payload.get("content") or "").strip()

    if content:
        _validate_content(content)

    # Kind
    kind = _validate_kind(payload.get("kind") or payload.get("type") or "text")

    # Color
    color_name = (payload.get("color") or "amber").strip().lower()
    color = _validate_color(color_name)

    # Rect (optional)
    rect_values: Optional[List[float]] = None
    if payload.get("rect") is not None:
        rect_values = _validate_rect(payload["rect"])

    # Source
    source_str = (payload.get("source") or "HUMAN").strip().upper()
    source = AnnotationSource.HUMAN if source_str == "HUMAN" else AnnotationSource.AI

    # Verdict and the check or task the comment belongs to
    is_verdict = _parse_bool_field(payload, "is_verdict") or False
    check_id = _validate_check_id(payload.get("check_id"))

    # The painted lines and words of a highlight
    quads, anchor_text = _parse_anchor(payload)
    if kind != AnnotationType.HIGHLIGHT and (quads is not None or anchor_text is not None):
        raise ValueError("quads and anchor_text are only valid on highlight annotations")

    # Grader name; undoing a delete sends the comment's old author as ``author_name``
    sent_author = payload.get("grader_name") or payload.get("author_name")
    grader_name = resolve_annotation_author(sent_author, language)

    # Drawing-specific fields
    drawing_style: Optional[str] = payload.get("drawing_style")
    points: Optional[List[List[float]]] = None
    stroke_width: Optional[float] = payload.get("stroke_width")
    stroke_opacity: Optional[float] = payload.get("stroke_opacity")
    stroke_color_rgb: Optional[List[int]] = None

    if payload.get("points") is not None:
        points = _validate_points(payload["points"])

    if payload.get("stroke_color_rgb") is not None:
        stroke_color_rgb = _validate_stroke_color_rgb(payload["stroke_color_rgb"])

    if kind == AnnotationType.TEXTBOX and rect_values is None:
        raise ValueError("rect required for textbox type")

    # --- Acquire lock, write annotation ---
    lock = _get_pdf_lock(pdf_path)
    with lock:
        with PDFAnnotator(pdf_path) as annotator:
            if not annotator.doc:
                raise RuntimeError("Failed to open PDF")

            page = annotator.doc[page_index]
            page_rect = page.cropbox
            page_width = page_rect.width or 612.0
            page_height = page_rect.height or 792.0

            # Build bbox — browser sends PDF coords (bottom-left origin).
            # PDFAnnotator.add_annotation uses BBox directly as PyMuPDF coords
            # for rect-based annotations, so we convert once here (like the
            # server does in its create handler).
            # Drawing points are converted internally by PDFAnnotator.
            native_rect: Optional[List[float]] = None
            native_quads: Optional[List[BBox]] = None
            if rect_values is not None:
                native_rect = list(pdf_rect_to_native(rect_values, page))

            restored: Optional[DeletedAnnotation] = None
            if deleted is not None:
                restored = deleted.find(
                    pdf_path,
                    page_index=page_index,
                    kind=kind.value,
                    content=content,
                    author=str(sent_author or "").strip(),
                    rect=native_rect,
                    points=points,
                )
            if restored is not None and restored.is_in(annotator):
                restored = None
            if restored is not None:
                # Drawn from what the comment was; ``give_back`` then writes the rest.
                content = restored.entry["content"]
                drawing_style = restored.entry.get("drawing_style") or "pen"
                points = restored.entry.get("points")
                stroke_color_rgb = restored.entry.get("stroke_color_rgb") or stroke_color_rgb
                native_rect = restored.entry["rect"]
            elif kind == AnnotationType.DRAWING:
                _validate_drawing(drawing_style, points, stroke_width, stroke_opacity)
            elif quads is not None:
                native_quads = [BBox.from_list(quad) for quad in _quads_to_native(quads, page)]

            bbox: Optional[BBox] = None
            if native_rect is not None:
                bbox = BBox.from_list(native_rect)
            elif native_quads:
                bbox = BBox(
                    x0=min(quad.x0 for quad in native_quads),
                    y0=min(quad.y0 for quad in native_quads),
                    x1=max(quad.x1 for quad in native_quads),
                    y1=max(quad.y1 for quad in native_quads),
                )
            else:
                # Generate default rect in PyMuPDF coords
                default_width = min(220.0, page_width - 96.0)
                default_height = 120.0
                x0 = 48.0
                y0 = max(48.0, page_height - default_height - 72.0)
                bbox = BBox(
                    x0=x0,
                    y0=y0,
                    x1=min(page_width - 48.0, x0 + default_width),
                    y1=min(page_height - 48.0, y0 + default_height),
                )

            annotation = PDFAnnotation(
                page_index=page_index,
                bbox=bbox,
                kind=kind,
                color=color,
                comment=content,
                check_id=check_id,
                is_system_generated=(source == AnnotationSource.AI),
                grader_name=grader_name,
                source=source,
                is_verdict=is_verdict,
                drawing_style=drawing_style,
                points=points,
                stroke_width=stroke_width,
                stroke_opacity=stroke_opacity,
                stroke_color_rgb=stroke_color_rgb,
                quads=native_quads,
                anchor_text=anchor_text,
            )

            # A new text box is upright on a turned page; a restored one keeps its direction.
            direction = page.rotation if restored is None else restored.entry.get("rotation")
            rotation_options = (
                {"textbox_rotation": direction}
                if annotation.kind == AnnotationType.TEXTBOX and direction
                else {}
            )
            if not annotator.add_annotation(annotation, **rotation_options):
                raise RuntimeError("Failed to add annotation to PDF")

            created = select_annotation_entry(
                annotator.get_annotations_on_page(page_index), stable_id=annotation.id, xref=None
            )
            if created is not None:
                if restored is not None:
                    restored.give_back(annotator, created["xref"])
                sign_changed_comment(annotator, page_index, created["xref"], grader_name)

            annotator.save()
            if deleted is not None and restored is not None:
                deleted.forget(pdf_path, restored)

            if created is not None:
                created = select_annotation_entry(
                    annotator.get_annotations_on_page(page_index),
                    stable_id=None,
                    xref=created["xref"],
                )
            created_serialized = serialize_annotation_entry(created)

            if not created_serialized:
                # Fallback: build a minimal response
                created_serialized = {
                    "type": annotation.kind.value,
                    "rect": bbox.to_list(),
                    "color": color.value,
                    "content": content,
                    "id": annotation.id,
                    "stable_id": annotation.id,
                    "xref": None,
                    "page_index": page_index,
                    "grader_name": grader_name,
                    "source": annotation.source.value,
                    "original_source": (
                        annotation.original_source.value if annotation.original_source else None
                    ),
                    "can_revert_to_ai": annotation.can_revert_to_ai(),
                    "is_verdict": annotation.is_verdict,
                }

    return {"success": True, "annotation": created_serialized}


def update_annotation(
    pdf_path: Path,
    annotation_id: str,
    payload: Dict[str, Any],
    *,
    language: Optional[str] = None,
) -> Dict[str, Any]:
    """Update an existing annotation.

    ``language`` is the exam's feedback language, used to sign a comment that has
    no author (or an earlier agent's English "Teacher").

    Raises ``ValueError`` on invalid input, ``FileNotFoundError`` if the
    annotation is not found.
    """
    _validate_annotation_id(annotation_id)
    xref_value, stable_id = resolve_annotation_identifier(annotation_id)

    # Parse and validate fields
    new_content: Optional[str] = payload.get("content")
    new_rect: Optional[List[float]] = None
    new_color: Optional[str] = payload.get("color")
    new_page_index: Optional[int] = payload.get("page_index")
    new_source: Optional[str] = payload.get("source")
    new_is_verdict: Optional[bool] = _parse_bool_field(payload, "is_verdict")
    new_points: Optional[List[List[float]]] = None
    new_stroke_color_rgb: Optional[List[int]] = None
    grader_name: Optional[str] = payload.get("grader_name")

    if payload.get("rect") is not None:
        new_rect = _validate_rect(payload["rect"])

    if payload.get("points") is not None:
        new_points = _validate_points(payload["points"])

    if payload.get("stroke_color_rgb") is not None:
        new_stroke_color_rgb = _validate_stroke_color_rgb(payload["stroke_color_rgb"])

    # Text-anchored highlight extend/shorten: per-line quads (same PDF
    # bottom-left space as ``rect``) plus the re-derived anchor phrase. Mirrors
    # the AEMS canvas/offline annotation handlers so Canvas-produced anchored
    # highlights opened through the local agent are not collapsed on edit.
    new_quads, new_anchor_text = _parse_anchor(payload)

    if new_content is not None:
        _validate_content(new_content)

    # Check at least one update field provided
    if (
        new_content is None
        and new_rect is None
        and new_color is None
        and new_page_index is None
        and new_source is None
        and new_is_verdict is None
        and new_points is None
        and new_stroke_color_rgb is None
        and new_quads is None
        and new_anchor_text is None
    ):
        raise ValueError(
            "Must provide at least one of: content, rect, color, page_index, "
            "source, is_verdict, points, stroke_color_rgb, quads, anchor_text"
        )

    # Build the canonical identifier for the shared package
    canonical_identifier = _scoped_identifier(stable_id, xref_value) or annotation_id

    lock = _get_pdf_lock(pdf_path)
    with lock:
        with PDFAnnotator(pdf_path) as annotator:
            page_count = annotator.doc.page_count if annotator.doc else 0
            if new_page_index is not None:
                new_page_index = _validate_page_index(new_page_index, page_count)

            # Author: payload > existing annotation author > label in the exam language
            if not grader_name:
                existing = annotator.find_annotation_by_id(canonical_identifier)
                if existing:
                    page_idx_existing, _annot_obj = existing
                    existing_xref = _annot_obj.xref
                    page_anns = annotator.get_annotations_on_page(page_idx_existing)
                    found = select_annotation_entry(page_anns, stable_id=None, xref=existing_xref)
                    if found:
                        grader_name = found.get("grader_name") or None
            grader_name = resolve_annotation_author(grader_name, language)

            # Convert rect from PDF-space (bottom-left origin) to
            # PyMuPDF-space (top-left origin), same as add_annotation does.
            rect_tuple = None
            quads_converted: Optional[List[List[float]]] = None
            if new_rect is not None or new_quads is not None:
                target_pg = new_page_index
                if target_pg is None:
                    found = annotator.find_annotation_by_id(canonical_identifier)
                    target_pg = found[0] if found else 0
                page_obj = annotator.doc[target_pg]
                if new_rect is not None:
                    rect_tuple = tuple(pdf_rect_to_native(list(new_rect), page_obj))
                if new_quads is not None:
                    quads_converted = _quads_to_native(new_quads, page_obj)

            # The text-anchored-highlight kwargs (new_quads / new_anchor_text) are
            # only understood by newer aems_pdf_annotator packages. Pass them ONLY
            # when actually set so a plain content/color/source edit still works
            # against an older installed package (the fix reaches the agent on the
            # next package re-install) instead of raising TypeError on every edit.
            _update_kwargs: dict[str, Any] = dict(
                annotation_identifier=canonical_identifier,
                new_content=new_content,
                new_rect=rect_tuple,
                new_color=new_color,
                new_page_index=new_page_index,
                grader_name=grader_name,
                new_source=new_source,
                new_is_verdict=new_is_verdict,
                new_points=new_points,
                new_stroke_color_rgb=new_stroke_color_rgb,
            )
            if quads_converted is not None:
                _update_kwargs["new_quads"] = quads_converted
            if new_anchor_text is not None:
                _update_kwargs["new_anchor_text"] = new_anchor_text
            try:
                update_result = annotator.update_annotation(**_update_kwargs)
            except TypeError as _kw_err:
                # Older installed package without highlight kwargs: retry without
                # them so non-highlight edits still succeed (highlight geometry is
                # simply not updated until the package is re-installed).
                if "new_quads" in _update_kwargs or "new_anchor_text" in _update_kwargs:
                    _update_kwargs.pop("new_quads", None)
                    _update_kwargs.pop("new_anchor_text", None)
                    update_result = annotator.update_annotation(**_update_kwargs)
                else:
                    raise _kw_err

            # Handle cross-page moves which return a tuple
            if isinstance(update_result, tuple):
                success, target_page, new_xref = update_result
                if success and new_xref is not None:
                    xref_value = new_xref
            else:
                success = update_result

            if not success:
                raise FileNotFoundError("Annotation not found or update failed")

            updated_ann: Optional[Dict[str, Any]] = None
            result = annotator.find_annotation_by_id(_scoped_identifier(stable_id, xref_value))
            if result:
                page_idx, updated_xref = result[0], result[1].xref
                sign_changed_comment(annotator, page_idx, updated_xref, grader_name)

            annotator.save()

            # Re-read annotations to find the updated one
            if result:
                updated_ann = select_annotation_entry(
                    annotator.get_annotations_on_page(page_idx),
                    stable_id=None,
                    xref=updated_xref,
                )

            serialized = serialize_annotation_entry(updated_ann)

    return {"success": True, "annotation": serialized}


def delete_annotation(
    pdf_path: Path, annotation_id: str, *, deleted: Optional[DeletedAnnotations] = None
) -> Dict[str, Any]:
    """Delete an annotation from the PDF; ``deleted`` remembers it for an undo.

    Raises ``FileNotFoundError`` if the annotation is not found.
    """
    _validate_annotation_id(annotation_id)
    xref_value, stable_id = resolve_annotation_identifier(annotation_id)

    canonical_identifier = _scoped_identifier(stable_id, xref_value) or annotation_id

    lock = _get_pdf_lock(pdf_path)
    with lock:
        with PDFAnnotator(pdf_path) as annotator:
            found = annotator.find_annotation_by_id(canonical_identifier)
            entry = found and select_annotation_entry(
                annotator.get_annotations_on_page(found[0]), stable_id=None, xref=found[1].xref
            )
            remembered = DeletedAnnotation.read(annotator, entry) if entry else None
            success = annotator.delete_annotation(canonical_identifier)
            if not success:
                raise FileNotFoundError("Annotation not found or delete failed")
            annotator.save()
            if deleted is not None and remembered is not None:
                deleted.remember(pdf_path, remembered)

    return {"success": True, "message": "Annotation deleted"}
