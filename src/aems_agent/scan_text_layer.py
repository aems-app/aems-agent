# SPDX-License-Identifier: AGPL-3.0-or-later

"""A scan is bundled without the text a scanner or a phone put behind it.

The same rule and the same thresholds as AEMS's pdf/scan_text_layer.py: the text goes only when
pictures fill the page and no pixel changes; every other page is read as it is. Here it is taken
out of the document held in memory. The file on disk is never written.
"""

from typing import Any

import fitz

# The share of a page its pictures fill on a scanned sheet.
_SCAN_PICTURE_SHARE = 0.8
_CHECK_DPI = 72
# The longest side AEMS renders a whole page at (pdf/region_render.py WHOLE_PAGE_MAX_SIDE_PX).
_WHOLE_PAGE_MAX_SIDE_PX = 10_000


def _is_scanned_sheet_with_text(page: Any) -> bool:
    """Whether pictures fill the page and text that is not drawn, or lies under them, is on it."""
    if not page.get_images():
        return False
    log = page.get_bboxlog()
    pictures = [at for at, (kind, _) in enumerate(log) if kind.startswith(("fill-im", "clip-im"))]
    boxes = (fitz.Rect(log[at][1]) & page.rect * page.derotation_matrix for at in pictures)
    filled = sum(box.width * box.height for box in boxes if not box.is_empty)
    if filled < _SCAN_PICTURE_SHARE * page.rect.width * page.rect.height:
        return False
    return any(
        kind == "ignore-text" or (kind.endswith("-text") and at < pictures[-1])
        for at, (kind, _) in enumerate(log)
    )


def whole_page_dpi(width: float, height: float, dpi: int) -> int:
    """``dpi`` for a whole page of this size in points, or less so its longest side fits.

    The same limit as AEMS's ``page_dpi``: an ordinary page keeps its resolution exactly.
    """
    longest = max(float(width), float(height))
    if longest * dpi / 72 <= _WHOLE_PAGE_MAX_SIDE_PX:
        return dpi
    return max(1, int(_WHOLE_PAGE_MAX_SIDE_PX * 72 / longest))


def _pixels(page: Any) -> bytes:
    dpi = whole_page_dpi(page.rect.width, page.rect.height, _CHECK_DPI)
    return bytes(page.get_pixmap(dpi=dpi, alpha=False).samples)


def _places_to_clear(page: Any) -> list[Any]:
    """The page, or each text on it apart from a text box: taking text there takes the box too."""
    # Both are places on the unturned page.
    boxes = [note.rect for note in page.annots(types=(fitz.PDF_ANNOT_FREE_TEXT,))]
    if not boxes:
        return [page.rect * page.derotation_matrix]
    texts = [fitz.Rect(at) for kind, at in page.get_bboxlog() if kind.endswith("-text")]
    return [text for text in texts if not any(text.intersects(box) for box in boxes)]


def _remove_text(page: Any, text: int) -> None:
    for place in _places_to_clear(page):
        page.add_redact_annot(place, fill=False)
    page.apply_redactions(
        images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE, text=text
    )


def _removable_text(content: bytes, number: int) -> int | None:
    """Which text can go from the page without changing a pixel of it; None for none.

    A stamp or a typed line on the scan is seen, so then only the text that is not drawn goes.
    """
    with fitz.open(stream=content) as document:
        page = document[number]
        before, layer = _pixels(page), page.get_text()
    for text in (fitz.PDF_REDACT_TEXT_REMOVE, fitz.PDF_REDACT_TEXT_REMOVE_INVISIBLE):
        with fitz.open(stream=content) as document:
            page = document[number]
            _remove_text(page, text)
            if page.get_text() != layer and _pixels(page) == before:
                return int(text)
    return None


def pages_with_a_layer(content: bytes) -> dict[int, int]:
    """For each scanned page of the PDF with scanner text, counted from 0: which text can go."""
    with fitz.open(stream=content) as document:
        if not document.is_pdf or document.needs_pass:
            return {}
        numbers = [page.number for page in document if _is_scanned_sheet_with_text(page)]
    found = {number: _removable_text(content, number) for number in numbers}
    return {number: text for number, text in found.items() if text is not None}


def remove_scan_text_layer(document: Any, content: bytes) -> list[int]:
    """Take the scanner's text out of ``document``, opened from ``content``; the pages, from 1."""
    layers = pages_with_a_layer(content)
    for number, text in layers.items():
        _remove_text(document[number], text)
    return [number + 1 for number in layers]
