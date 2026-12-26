# SPDX-License-Identifier: AGPL-3.0-or-later

"""Grading bundle generation for local-mode grading.

Reads a submission PDF, extracts text and optionally renders page images,
detects handwriting/OCR quality signals, and returns a structured bundle
for the server's grading service.
"""

import base64
import hashlib
import json
import logging
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

import fitz  # PyMuPDF
from PIL import Image

from aems_agent.grader_orders import orders_the_grader
from aems_agent.invisible_text import is_the_picture_of_a_paper, text_a_reader_sees
from aems_agent.pdf_integrity import PdfIntegrity, document_integrity
from aems_agent.scan_text_layer import (
    remove_scan_text_layer,
    sheets_without_text,
    typed_over_pictures,
    whole_page_dpi,
)

logger = logging.getLogger(__name__)

# Minimum text length per page to consider "has substantial text"
_MIN_TEXT_LENGTH = 50

# Upper bound on rendered pixels per page (defence against a PDF whose MediaBox
# declares enormous page dimensions: `get_pixmap` allocates width×height×3 bytes,
# so a tiny file with a 50000pt page would otherwise force a multi-GB
# allocation). 100 MP is far above any real exam page — A4 at 600 dpi is ~35 MP,
# A3 ~70 MP — so this never alters normal renders; it only scales down a
# pathological page's effective dpi to keep the allocation bounded (~300 MB max).
_MAX_RENDER_PIXELS = 100_000_000


def _safe_render_dpi(width: float, height: float, dpi: int) -> int:
    """Return *dpi*, reduced if needed so the rendered page stays under the cap.

    ``width``/``height`` are PDF point dimensions (1/72 inch). Returns the
    original dpi unchanged for any page that renders under ``_MAX_RENDER_PIXELS``
    (i.e. every realistic exam page); for an oversized page it returns a smaller
    dpi so ``width×height`` pixels fit the cap, preserving aspect ratio.

    Before that the longest side is kept within the length AEMS renders a whole page at, so a
    long page (a phone scan stored with its pixel size as its page size) has the server's size.
    """
    dpi = whole_page_dpi(width, height, dpi)
    zoom = dpi / 72.0
    pixels = (width * zoom) * (height * zoom)
    if pixels <= _MAX_RENDER_PIXELS or pixels <= 0:
        return dpi
    scale = (_MAX_RENDER_PIXELS / pixels) ** 0.5
    return max(1, int(dpi * scale))


# Below this threshold (chars per page area unit), page is considered "low text"
_LOW_TEXT_DENSITY_THRESHOLD = 0.0001

# Tokens that indicate mathematical/formula content on a page.
_MATH_TOKENS = [
    "\\frac",
    "\\sum",
    "\\int",
    "\\sqrt",
    "\\partial",
    "\\infty",
    "\\alpha",
    "\\beta",
    "\\gamma",
    "\\delta",
    "\\epsilon",
    "\\sigma",
    "\\theta",
    "\\lambda",
    "\\mu",
    "\\phi",
    "\\omega",
    "\\pi",
    "≥",
    "≤",
    "≠",
    "≈",
    "∑",
    "∫",
    "√",
    "∂",
    "∞",
    "→",
    "⇒",
]
_MATH_OPERATORS = set("=+-/^×·∙")


def _page_has_formulas(text: str) -> bool:
    """Return True if the page text looks formula-heavy (matches server logic)."""
    math_score = 0
    lower = text.lower()
    for tok in _MATH_TOKENS:
        math_score += lower.count(tok.lower())
    for ch in text:
        if ch in _MATH_OPERATORS:
            math_score += 1
    return math_score >= 10


def _page_has_images(page: Any) -> bool:
    """Return True if the PDF page contains embedded images or drawings."""
    try:
        return len(page.get_images(full=False)) > 0 or len(page.get_drawings()) > 0
    except Exception:
        return False


_PAGE_READING = "scan-text-9"
# The modes that send a picture of a page. In every other mode the text is all the server gets.
_PICTURE_STRATEGIES = frozenset({"multimodal", "smart"})


def get_cache_key(
    pdf_path: Path,
    strategy: str,
    dpi: int,
    max_pages: Optional[int],
    *,
    source_pdf_sha256: str | None = None,
) -> str:
    """Build a cache key from source bytes, suffix and request parameters."""
    digest = source_pdf_sha256 or hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    # The last part names how pages are read: a bundle kept by an agent that read them another
    # way (with the scanner's text of a scan, with words no reader can see, without a look for
    # an order to the grader, or without every word of a page beside its picture, also of a page
    # with few words whose text is cleared) is made again.
    params = f"{strategy}:{dpi}:{max_pages}:{_PAGE_READING}"
    raw = f"{digest}|{pdf_path.suffix.lower()}|{params}"
    return hashlib.sha256(raw.encode()).hexdigest()


def get_cache_path(
    cache_dir: Path,
    cache_key: str,
    strategy: str,
    dpi: int,
    max_pages: Optional[int],
) -> Path:
    """Build the filesystem path for a cached bundle."""
    filename = f"{strategy}_{dpi}_{max_pages}_{cache_key}.json"
    return cache_dir / filename


def _held_bundle(
    strategy: str,
    reason: PdfIntegrity,
    digest: str | None = None,
) -> Dict[str, Any]:
    bundle: Dict[str, Any] = {
        "bundle_version": 1,
        "strategy": strategy,
        "pages": [],
        "source_pdf_integrity": reason,
    }
    if digest is not None:
        bundle["source_pdf_sha256"] = digest
    return bundle


def _opened(content: bytes, suffix: str) -> Any:
    """The bytes opened under the name of their file, as AEMS opens the file by its path.

    MuPDF tells a PDF from its first 4 KB or from its name: one that begins late has the name only.
    """
    return fitz.open(stream=content, filetype="pdf" if suffix.lower() == ".pdf" else None)


def _without_scanner_text(doc: Any, content: bytes, suffix: str) -> Any:
    """``doc`` without the text a scanner put behind a scan.

    A failure here bundles the file as it is: the layer is a flaw in it, not a reason to stop.
    """
    try:
        pages = remove_scan_text_layer(doc, content)
    except Exception as exc:
        logger.warning("The scanner's text could not be removed (%s)", type(exc).__name__)
        unchanged = _opened(content, suffix)
        doc.close()
        return unchanged
    if pages:
        logger.info("Bundled without the scanner's text on pages %s", pages)
    return doc


def _typed_over_pictures(doc: Any, texts: list[str]) -> list[int]:
    """The pages AEMS tells the teacher about; a file that cannot be compared has none.

    ``texts`` is the text of the pages that are sent, from the first page on.
    """
    try:
        return typed_over_pictures(doc, dict(enumerate(texts, start=1)))
    except Exception as exc:
        logger.warning("The pictures could not be compared (%s)", type(exc).__name__)
        return []


def _orders_to_the_grader(doc: Any, scans: frozenset[int], pages_sent: int) -> list[int]:
    """The pages, from 1, whose typed text tells the grader what to do.

    All text of a page is searched, also the words no reader can see: they are not sent, so AEMS
    cannot find an order in them. A sheet that goes out as its picture has no typed text. A
    search that fails names no page: the bundle is made all the same.
    """
    try:
        return [
            number
            for number in range(1, pages_sent + 1)
            if number not in scans and orders_the_grader(doc[number - 1].get_text("text"))
        ]
    except Exception as exc:
        logger.warning(
            "The pages could not be searched for an order to the grader (%s)", type(exc).__name__
        )
        return []


def _page_text(page: Any, scans: frozenset[int], with_pictures: bool) -> str:
    """The text sent for the page: none for a scan, which goes out as its picture.

    What is left on a scan is a stamp or a header. The server reads a page from its picture
    only when no text comes with it; with the stamp as its text the page passes for a typed one.
    A typed page goes out without the words no reader can see, as AEMS reads it.

    In a mode that sends no picture, the picture of a paper keeps what the scanner read on it,
    however it is written: left out, the page would go out empty and count as not handed in.
    """
    if page.number + 1 in scans:
        return ""
    seen = text_a_reader_sees(page)
    if (
        with_pictures
        or len(seen.strip()) >= _MIN_TEXT_LENGTH
        or not is_the_picture_of_a_paper(page)
    ):
        return seen
    return str(page.get_text("text"))


def _every_word(page: Any, scans: frozenset[int], sent: str) -> Optional[str]:
    """Every word of the page, when some were left out of the text ``sent`` for it; else None.

    AEMS checks the mask over a name on the picture of a page against the words of the page. A
    white heading on a photo is left out of the text, and everybody reads it on the picture. So
    is every word of a typed page with few of them, whose text is cleared so that the grading
    reads the picture: a short cover "Namn: ..." is among these. Only that check reads the
    words; they are no part of the text that is graded. A scan whose text is taken away has only
    the scanner's reading, which names nothing here.
    """
    if page.number + 1 in scans:
        return None
    words = str(page.get_text("text"))
    return words if words != sent else None


def generate_bundle(
    pdf_path: Path,
    strategy: str = "text_only",
    dpi: int = 150,
    max_pages: Optional[int] = None,
    cache_dir: Optional[Path] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Generate a grading input bundle from a submission PDF.

    Args:
        pdf_path: Path to the submission PDF.
        strategy: 'text_only', 'multimodal', or 'smart'.
        dpi: Image rendering DPI (only used when images are rendered).
        max_pages: Limit the number of pages processed (None = all).
        cache_dir: Directory for bundle caching (None = no caching).
        force_refresh: If True, bypass the cache.

    Returns:
        Bundle dict with bundle_version, strategy, pages, metadata.

    Raises:
        FileNotFoundError: If pdf_path does not exist.
    """
    try:
        content = pdf_path.read_bytes()
    except FileNotFoundError:
        raise
    except OSError:
        return _held_bundle(strategy, "unreadable")
    digest = hashlib.sha256(content).hexdigest()

    cached_path = None
    if cache_dir:
        cache_key = get_cache_key(pdf_path, strategy, dpi, max_pages, source_pdf_sha256=digest)
        cached_path = get_cache_path(cache_dir, cache_key, strategy, dpi, max_pages)

    if cached_path is not None and not force_refresh:
        try:
            cached = json.loads(cached_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached.get("source_pdf_sha256") == digest:
                return cached
        except (ValueError, OSError):
            pass  # Cache missing or corrupted, regenerate.

    try:
        doc = _opened(content, pdf_path.suffix)
    except Exception:  # MuPDF uses several exception families for open errors.
        return _held_bundle(strategy, "unreadable", digest)
    try:
        try:
            reason = document_integrity(doc, pdf_path.suffix, content)
        except Exception:  # Match the server's fallback when inspection fails.
            reason = "unreadable"
        if reason is not None:
            return _held_bundle(strategy, reason, digest)

        # A scan goes out without the scanner's text only with its picture: sent with neither,
        # its answer counts as not handed in on the server.
        scans: frozenset[int] = frozenset()
        if strategy in _PICTURE_STRATEGIES:
            doc = _without_scanner_text(doc, content, pdf_path.suffix)
            scans = sheets_without_text(doc)
        total_pages = len(doc)
        pages_to_process = min(total_pages, max_pages) if max_pages else total_pages

        # Before words are left out of the text that is sent.
        orders = _orders_to_the_grader(doc, scans, pages_to_process)
        with_pictures = strategy in _PICTURE_STRATEGIES
        texts = [_page_text(doc[i], scans, with_pictures) for i in range(pages_to_process)]

        pages: List[Dict[str, Any]] = []
        handwriting_pages = 0
        total_text_quality = 0.0

        # Pre-scan: detect if any page has handwriting (low extractable text).
        # This must run before the main loop so the "smart" strategy can
        # decide to include images for ALL pages of handwritten documents.
        doc_has_handwriting = False
        if strategy == "smart":
            for j in range(pages_to_process):
                pg = doc[j]
                if len(texts[j].strip()) < _MIN_TEXT_LENGTH and pg.rect.width * pg.rect.height > 0:
                    doc_has_handwriting = True
                    break

        for i in range(pages_to_process):
            page = doc[i]
            text = texts[i]
            rect = page.rect
            width = rect.width
            height = rect.height

            # Handwriting heuristic: low text density
            page_area = width * height
            is_low_text = len(text.strip()) < _MIN_TEXT_LENGTH

            if is_low_text and page_area > 0:
                handwriting_pages += 1

            # Per-page visual content detection (for smart strategy)
            has_figures = _page_has_images(page)
            has_formulas = _page_has_formulas(text)

            # A page "needs vision" when we plan to include an image for it.
            # The server's bundle_adapter uses has_handwriting / needs_ocr to
            # decide whether pre_rendered_images apply to this page, so these
            # flags must be True whenever we render an image.
            page_needs_vision = (
                (is_low_text or doc_has_handwriting or has_figures or has_formulas)
                if strategy == "smart"
                else (strategy == "multimodal")
            )

            # For handwritten pages, PyMuPDF's get_text() produces garbled
            # characters that confuse the LLM (it tries to interpret garbage
            # text instead of looking at the image). Clear the text only on
            # the specific low-text pages so the LLM relies on visual content
            # for those, while the long typed pages keep their native text
            # for downstream native-text routing on the server. The earlier
            # doc-wide gate (`doc_has_handwriting`) zeroed text on every
            # page of typed reports that happen to start with a short cover
            # (Phase 9 salmi_simon.pdf, 2026-05-13).
            effective_text = text
            if is_low_text and strategy == "smart":
                effective_text = ""

            page_data: Dict[str, Any] = {
                "page_number": i + 1,
                "text": effective_text,
                "width": width,
                "height": height,
                "has_handwriting": page_needs_vision,
                "needs_ocr": page_needs_vision,
                "has_figures": has_figures,
                "has_formulas": has_formulas,
            }

            # Text quality estimation (text density as proxy)
            text_density = len(text.strip()) / page_area if page_area > 0 else 0.0
            page_quality = min(1.0, text_density / 0.001) if page_area > 0 else 0.0
            total_text_quality += page_quality

            # Image rendering based on strategy.
            # Matches server-side logic in processing.py:needs_vision_refinement:
            #   - handwritten docs: all pages get images (garbled OCR)
            #   - printed docs: pages with embedded figures or formulas get images
            #     (text extraction misses diagrams and math notation)
            needs_image = False
            if strategy == "multimodal":
                needs_image = True
            elif strategy == "smart":
                needs_image = (
                    is_low_text  # very little extractable text
                    or doc_has_handwriting  # any page is handwritten → all need images
                    or has_figures  # page has embedded images / diagrams
                    or has_formulas  # page has math notation
                )
            # text_only: never render images

            if needs_image:
                render_dpi = _safe_render_dpi(width, height, dpi)
                if render_dpi != dpi:
                    logger.warning(
                        "Page %d has oversized dimensions (%.0fx%.0f pt); "
                        "reducing render dpi %d->%d to bound memory",
                        i + 1,
                        width,
                        height,
                        dpi,
                        render_dpi,
                    )
                pixmap = page.get_pixmap(dpi=render_dpi, alpha=False)
                image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                webp_buffer = BytesIO()
                # Lossy WebP at quality=85 — matches the server-side encoder
                # in providers/ollama/provider.py and the rest of the AEMS
                # image pipeline. Lossless WebP at quality=95 was producing
                # 50-150 MB JSON bundles for multi-page handwritten exams,
                # which exceeded the AEMS server's request-body cap and broke
                # offline-local grading (Zohar's 413 at 39%, 2026-05-26).
                # Vision LLMs do not benefit from lossless input.
                image.save(webp_buffer, format="WEBP", quality=85, method=6)
                img_bytes = webp_buffer.getvalue()
                encoded_image = base64.b64encode(img_bytes).decode("ascii")
                page_data["image_base64"] = encoded_image
                # Compatibility alias for consumers that expect a plural image list.
                page_data["images"] = [encoded_image]
                every_word = _every_word(page, scans, effective_text)
                if every_word is not None:
                    page_data["all_text"] = every_word
            else:
                page_data["images"] = []

            pages.append(page_data)

        avg_quality = total_text_quality / pages_to_process if pages_to_process > 0 else 0.0

        bundle: Dict[str, Any] = {
            "bundle_version": 1,
            "strategy": strategy,
            "pages": pages,
            "source_pdf_sha256": digest,
            "metadata": {
                "page_count": pages_to_process,
                "total_pages": total_pages,
                "has_handwriting": handwriting_pages > 0,
                "avg_ocr_quality": round(avg_quality, 3),
                "bundle_size_bytes": 0,  # Placeholder, updated after serialization
                "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            },
        }

        named = _typed_over_pictures(doc, texts)
        if named:
            bundle["metadata"]["typed_over_pictures"] = named
        if orders:
            bundle["metadata"]["order_to_the_grader"] = orders

        # Calculate size and update
        bundle_json = json.dumps(bundle, ensure_ascii=False)
        bundle["metadata"]["bundle_size_bytes"] = len(bundle_json.encode("utf-8"))

    finally:
        doc.close()

    # Write to cache
    if cached_path is not None:
        try:
            cached_path.parent.mkdir(parents=True, exist_ok=True)
            cached_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        except OSError:
            logger.warning("Failed to write bundle cache at %s", cached_path)

    return bundle
