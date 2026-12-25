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
# A scanning service types a line or two on a sheet: course, date, code, page number.
_STAMP_CHARS = range(50, 301)
# The longest side AEMS renders a whole page at (pdf/region_render.py WHOLE_PAGE_MAX_SIDE_PX).
_WHOLE_PAGE_MAX_SIDE_PX = 10_000


def _last_picture_of_a_sheet(page: Any, log: list[Any]) -> int | None:
    """Where in the drawing order ``log`` the last picture is, when pictures fill the page."""
    if not page.get_images():
        return None
    pictures = [at for at, (kind, _) in enumerate(log) if kind.startswith(("fill-im", "clip-im"))]
    boxes = (fitz.Rect(log[at][1]) & page.rect * page.derotation_matrix for at in pictures)
    filled = sum(box.width * box.height for box in boxes if not box.is_empty)
    if filled < _SCAN_PICTURE_SHARE * page.rect.width * page.rect.height:
        return None
    return pictures[-1]


def _is_scanned_sheet_with_text(page: Any) -> bool:
    """Whether pictures fill the page and text that is not drawn, or lies under them, is on it."""
    log = page.get_bboxlog()
    last = _last_picture_of_a_sheet(page, log)
    return last is not None and any(
        kind == "ignore-text" or (kind.endswith("-text") and at < last)
        for at, (kind, _) in enumerate(log)
    )


def stamped_sheets(document: Any) -> set[int]:
    """The pages, from 1, that are the picture of a paper with only a stamp typed on it.

    The same rule as AEMS's: a service stamps every sheet, so these are more than the typed pages;
    the title on the picture of a report's cover is no stamp.
    """
    characters = {page.number: len(page.get_text("text").strip()) for page in document}
    stamped = {
        number + 1
        for number, count in characters.items()
        if count in _STAMP_CHARS
        and _last_picture_of_a_sheet(document[number], document[number].get_bboxlog()) is not None
        and not _is_scanned_sheet_with_text(document[number])
    }
    with_text = sum(count >= _STAMP_CHARS.start for count in characters.values())
    return stamped if 2 * len(stamped) > with_text else set()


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
    The text is taken from the page that was drawn as it is, so the picture of a scan is read
    once. Only a page with seen text is opened again: taken text does not come back.
    """
    before: bytes | None = None
    layer = ""
    for text in (fitz.PDF_REDACT_TEXT_REMOVE, fitz.PDF_REDACT_TEXT_REMOVE_INVISIBLE):
        with fitz.open(stream=content) as document:
            page = document[number]
            if before is None:
                before, layer = _pixels(page), page.get_text()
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
