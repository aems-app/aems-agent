# SPDX-License-Identifier: AGPL-3.0-or-later

"""A scan is bundled without the text a scanner or a phone put behind it.

The same rule and the same thresholds as AEMS's pdf/scan_text_layer.py: the text goes only when
pictures fill the page and no pixel changes; every other page is read as it is. Here it is taken
out of the document held in memory. The file on disk is never written.
"""

import re
from collections import Counter
from collections.abc import Mapping
from hashlib import sha256
from typing import Any

import fitz

# The share of a page its pictures fill on a scanned sheet.
_SCAN_PICTURE_SHARE = 0.8
# The note to the teacher takes nothing away, so it also looks at a scan with wide margins.
_NOTED_PICTURE_SHARE = 0.4
# What ``get_texttrace`` calls text in the invisible mode.
_NOT_DRAWN = 3
# Of 255: a rest of opacity that no reader sees.
_UNSEEN_ALPHA = 25
_CHECK_DPI = 72
# A scanning service types course, date, code and page number on a sheet, often on paper left free
# beside a smaller picture. With less text a sheet is no page of text for AEMS.
_LEAST_TEXT = 50
_STAMPED_PICTURE_SHARE = 0.5
_STAMP_MARGIN = 0.12
_STAMP_SAME_WORDS = 0.6
# The longest side AEMS renders a whole page at (pdf/region_render.py WHOLE_PAGE_MAX_SIDE_PX).
_WHOLE_PAGE_MAX_SIDE_PX = 10_000


def _turn_of(page: Any) -> tuple[float, float, float, float, float, float]:
    """How a place on the page before it is turned lies on the drawn page.

    The shift is taken from the size of the drawn page. ``rotation_matrix`` takes it from the page
    without its unit (/UserUnit), which points beside a turned page that has one.
    """
    a, b, c, d, _, _ = page.rotation_matrix
    width, height = float(page.rect.width), float(page.rect.height)
    if abs(b) > 0.5:
        width, height = height, width
    return (
        a,
        b,
        c,
        d,
        max(0.0, -a * width) + max(0.0, -c * height),
        max(0.0, -b * width) + max(0.0, -d * height),
    )


def _unturned(page: Any) -> Any:
    """The page before it is turned: what is on it is placed there.

    Also for a page with a unit of its own (/UserUnit), where ``derotation_matrix`` points beside it.
    """
    return page.rect * ~fitz.Matrix(*_turn_of(page))


def _last_picture_of_a_sheet(
    page: Any, log: list[Any], share: float = _SCAN_PICTURE_SHARE
) -> int | None:
    """Where in the drawing order ``log`` the last picture is, when pictures fill the page."""
    if not page.get_images():
        return None
    pictures = [at for at, (kind, _) in enumerate(log) if kind.startswith(("fill-im", "clip-im"))]
    boxes = (fitz.Rect(log[at][1]) & _unturned(page) for at in pictures)
    filled = sum(box.width * box.height for box in boxes if not box.is_empty)
    if filled < share * page.rect.width * page.rect.height:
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


def _in_the_margins(page: Any, words: list[Any]) -> bool:
    paper = _unturned(page)
    side, end = _STAMP_MARGIN * paper.width, _STAMP_MARGIN * paper.height
    return all(
        right <= paper.x0 + side
        or left >= paper.x1 - side
        or bottom <= paper.y0 + end
        or top >= paper.y1 - end
        for left, top, right, bottom, *_ in words
    )


def _same_words(one: Counter[str], other: Counter[str]) -> bool:
    shared, either = sum((one & other).values()), sum((one | other).values())
    return shared >= _STAMP_SAME_WORDS * either


def sheets_without_text(document: Any) -> frozenset[int]:
    """The pages, from 1, that are the picture of a paper with at most a stamp typed on it.

    The same rule as AEMS's: with less than ``_LEAST_TEXT`` a sheet is no page of text. A longer
    stamp stands in the margins, or says nearly the same on another such sheet: a code or a page
    number may differ. The title on the picture of a report's cover does neither, nor does what is
    typed on the background of a slide.
    """
    found: set[int] = set()
    said: dict[int, Counter[str]] = {}
    for page in document:
        text = page.get_text("text").strip()
        short = len(text) < _LEAST_TEXT
        share = _SCAN_PICTURE_SHARE if short else _STAMPED_PICTURE_SHARE
        if _last_picture_of_a_sheet(page, page.get_bboxlog(), share) is None:
            continue
        if short or _in_the_margins(page, page.get_text("words")):
            found.add(page.number + 1)
        if not short:
            said[page.number + 1] = Counter(re.findall(r"[^\W\d_]+", text.lower()))
    return frozenset(found) | {
        number
        for number, words in said.items()
        if words and any(at != number and _same_words(words, other) for at, other in said.items())
    }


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
        return [_unturned(page)]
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
        with fitz.open(stream=content, filetype="pdf") as document:
            page = document[number]
            if before is None:
                before, layer = _pixels(page), page.get_text()
            _remove_text(page, text)
            if page.get_text() != layer and _pixels(page) == before:
                return int(text)
    return None


def pages_with_a_layer(content: bytes) -> dict[int, int]:
    """For each scanned page of the PDF with scanner text, counted from 0: which text can go."""
    with fitz.open(stream=content, filetype="pdf") as document:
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


def _pages_with_their_own_picture(document: Any) -> set[int]:
    """The pages whose largest picture is on no other page: that of a scan, not a background."""
    largest = {}
    for page in document:
        pictures = page.get_images()
        if pictures:
            xref, *_ = max(pictures, key=lambda item: item[2] * item[3])
            # The bytes, not the number: some programs store a background once for every page.
            largest[page.number] = sha256(document.xref_stream_raw(xref)).digest()
    times = Counter(largest.values())
    return {number for number, picture in largest.items() if times[picture] == 1}


def _pictures(log: list[Any]) -> list[tuple[int, Any]]:
    """Each picture in the drawing order ``log``: where in the order, and its place."""
    return [
        (at, fitz.Rect(box))
        for at, (kind, box) in enumerate(log)
        if kind.startswith(("fill-im", "clip-im"))
    ]


def _middle(box: Any) -> Any:
    return (box.tl + box.br) / 2


def _lies_on_the_pictures(page: Any, log: list[Any]) -> bool:
    """Whether most words stand on a picture; the caption of a large figure stands beside it."""
    pictures = [box for _, box in _pictures(log)]
    middles = [_middle(fitz.Rect(word[:4])) for word in page.get_text("words")]
    return 2 * sum(any(at in box for box in pictures) for at in middles) > len(middles)


def _is_hidden_on_the_pictures(page: Any, log: list[Any]) -> bool:
    """Whether most letters on the pictures are not seen: not drawn, clear, or under a picture.

    A scanner hides what it read from the sheet. The labels of a figure are drawn on it.
    """
    pictures = _pictures(log)
    hidden = seen = 0
    for text in page.get_texttrace():
        middle = _middle(fitz.Rect(text["bbox"]))
        under = [at for at, box in pictures if middle in box]
        if not under:
            continue
        if (
            text["type"] == _NOT_DRAWN
            or 255 * text["opacity"] <= _UNSEEN_ALPHA
            or text["seqno"] < max(under)
        ):
            hidden += len(text["chars"])
        else:
            seen += len(text["chars"])
    return hidden > seen


def _is_a_scan_with_text(page: Any) -> bool:
    """Whether the text of the page lies on pictures as a scanner's does.

    On a whole sheet every text counts. A smaller picture with typed words on it is a figure
    with labels, so there only hidden text counts.
    """
    log = page.get_bboxlog()
    if _last_picture_of_a_sheet(page, log, _NOTED_PICTURE_SHARE) is None:
        return False
    if not _lies_on_the_pictures(page, log):
        return False
    return _last_picture_of_a_sheet(page, log) is not None or _is_hidden_on_the_pictures(page, log)


def typed_over_pictures(document: Any, texts: Mapping[int, str]) -> list[int]:
    """The pages, from 1, whose text is sent as typed although it lies on a picture of the page.

    The same rule as AEMS's. They are a scan whose text is written in a way this module does not
    know, or whose picture leaves wide margins. Each page is judged by itself: such sheets can
    follow typed pages. One such page in a longer file is a cover. A figure with typed labels on
    it is not such a sheet. ``texts`` is what is sent as the text of each page, by its number:
    nothing for a sheet that goes out as its picture, and no words that are left out.
    """
    own_picture = _pages_with_their_own_picture(document)
    found = [
        number
        for number, text in sorted(texts.items())
        if len(text.strip()) >= _LEAST_TEXT
        and number - 1 in own_picture
        and _is_a_scan_with_text(document[number - 1])
    ]
    return found if len(found) >= min(2, len(document)) else []
