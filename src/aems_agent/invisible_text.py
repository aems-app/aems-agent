# SPDX-License-Identifier: AGPL-3.0-or-later

"""A typed page is bundled without the words no reader can see.

The same rule and the same thresholds as text_a_reader_sees in AEMS's pdf/invisible_text.py; a
change there belongs here too. Left out is text in the invisible mode or almost without opacity,
in the colour of what is behind it, under opaque boxes or a blank picture, or in type too small to
read. The text layer of a scan is written in the same ways, so nothing that touches a picture with
ink, no invisible text of a scanned page, and nothing with ink in its place is left out.
"""

import logging
import math
from functools import cached_property
from typing import Any, Callable, List, Optional, Tuple

import fitz

from aems_agent.scan_text_layer import whole_page_dpi

logger = logging.getLogger(__name__)

# Type smaller than this is a speck. Labels in a scaled figure are 2 pt and more.
_SPECK_FONT_SIZE = 1.0
# A font of bitmap letters can say a size of 0.1 and draw letters of 7 pt, so the letters must be small
# too. The box of a letter is up to twice the font size.
_SPECK_LETTER_BOX = 2.0
# Below this size a whole sentence is hidden as well; a short label can be an index in a small figure.
_SMALL_FONT_SIZE = 2.0
_SENTENCE_LETTERS = 20
# Of 255: a difference in colour, and a rest of opacity, that no reader sees.
_UNSEEN_CONTRAST = 20
_UNSEEN_ALPHA = 25
# Darker text than this is not compared with its background, so an ordinary page need not be drawn.
_DARK_TEXT = 60
# A picture that covers this share of the page is a scan when invisible text lies on it.
_SCAN_SHARE = 0.25
# More areas over one text than this are not compared; the text then stays.
_MAX_COVERS = 64
# The small drawing, and one sharp enough to show the strokes of small pale type.
_BACKGROUND_SAMPLE_DPI = 36
_SHARP_DPI = 200

_Box = Tuple[float, float, float, float]


def color_to_rgb(color: Optional[int]) -> Tuple[int, int, int]:
    """The colour number of a span (0xRRGGBB) as (r, g, b), each 0-255."""
    number = int(color or 0)
    return ((number >> 16) & 0xFF, (number >> 8) & 0xFF, number & 0xFF)


def _extract_span_bbox(span: Any) -> Optional[_Box]:
    box = span.get("bbox")
    return (float(box[0]), float(box[1]), float(box[2]), float(box[3])) if box else None


def _touches(first: _Box, second: _Box) -> bool:
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )


def _contains(outer: _Box, inner: _Box) -> bool:
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and outer[2] >= inner[2]
        and outer[3] >= inner[3]
    )


def _is_speck(span: Any) -> bool:
    """Whether every letter is too small to read: by its font size and by the box it is drawn in."""
    size = float(span.get("size") or 0.0)
    limit = _SPECK_FONT_SIZE
    if len(_span_text(span).strip()) >= _SENTENCE_LETTERS:
        limit = _SMALL_FONT_SIZE
    if not 0 < size < limit:
        return False
    boxes = [box for box in map(_extract_span_bbox, span.get("chars") or []) if box is not None]
    return bool(boxes) and all(
        max(box[2] - box[0], box[3] - box[1]) < _SPECK_LETTER_BOX * limit for box in boxes
    )


def _cover(covers: List[_Box], box: _Box) -> bool:
    """Whether the areas together cover the whole of ``box``."""
    xs = sorted({box[0], box[2], *(x for c in covers for x in c[::2] if box[0] < x < box[2])})
    ys = sorted({box[1], box[3], *(y for c in covers for y in c[1::2] if box[1] < y < box[3])})
    return all(
        any(_contains(cover, (left, top, right, bottom)) for cover in covers)
        for left, right in zip(xs, xs[1:])
        for top, bottom in zip(ys, ys[1:])
    )


def _spread(pixmap: Any, area: Tuple[int, int, int, int]) -> int:
    """The largest difference in one colour channel among the pixels of ``area``, which is not empty."""
    left, top, right, bottom = area
    samples, n, stride = pixmap.samples, pixmap.n, pixmap.stride
    spreads = []
    for channel in range(n):
        rows = [
            samples[row * stride + left * n + channel : row * stride + right * n : n]
            for row in range(top, bottom)
        ]
        spreads.append(max(map(max, rows)) - min(map(min, rows)))
    return int(max(spreads))


class _DrawnPage:
    """What a page draws and in which order, to tell text that cannot be seen."""

    def __init__(self, page: Any) -> None:
        self._page = page
        self._log: List[Tuple[str, _Box]] = [
            (str(entry[0]), tuple(entry[1])) for entry in page.get_bboxlog()
        ]
        self._pictures = [(at, box) for at, (kind, box) in enumerate(self._log) if "image" in kind]
        self._fills = [(at, box) for at, (kind, box) in enumerate(self._log) if kind == "fill-path"]
        area = float(page.rect.width) * float(page.rect.height)
        pictured = sum((box[2] - box[0]) * (box[3] - box[1]) for _at, box in self._pictures)
        self._mostly_pictures = pictured >= _SCAN_SHARE * area
        # On a scanned page also the invisible text beside the picture was read from paper.
        self._is_scan = self._mostly_pictures and any(
            _touches(box, picture)
            for kind, box in self._log
            if kind == "ignore-text"
            for _at, picture in self._pictures
        )

    @cached_property
    def _pixmap(self) -> Any:
        return self._page.get_pixmap(dpi=_BACKGROUND_SAMPLE_DPI, alpha=False)

    @cached_property
    def _blank_pictures(self) -> List[Tuple[int, _Box]]:
        """Pictures of one single colour on a page of text: nothing was read from them."""
        if self._mostly_pictures:
            return []
        return [(at, box) for at, box in self._pictures if self._contrast(box) == 0]

    def hides(self, span: Any) -> bool:
        """Whether nobody can see this span. In doubt it is visible."""
        box = _extract_span_bbox(span)
        if box is None or not _span_text(span).strip():
            return False
        alpha = span.get("alpha", 255)
        if alpha == 0 and self._is_scan:
            return False
        if any(
            _touches(box, picture) and (at, picture) not in self._blank_pictures
            for at, picture in self._pictures
        ):
            return False
        if _is_speck(span):
            return True
        return (
            alpha <= _UNSEEN_ALPHA or self._is_covered(box) or self._matches_its_place(span, box)
        ) and self._is_blank(box)

    def _is_covered(self, box: _Box) -> bool:
        """Whether the whole of the text is painted over after it was drawn, by one area or by several."""
        areas = [*self._fills, *(self._blank_pictures if self._pictures else [])]
        touching = [(at, area) for at, area in areas if _touches(box, area)]
        if not touching:
            return False
        texts = (
            at
            for at, (kind, text) in enumerate(self._log)
            if kind == "fill-text" and _touches(box, text)
        )
        drawn = next(texts, len(self._log))
        covers = [area for at, area in touching if at > drawn]
        return 0 < len(covers) <= _MAX_COVERS and _cover(covers, box)

    def _matches_its_place(self, span: Any, box: _Box) -> bool:
        """Whether light text has the colour that the drawn page has there."""
        colour = color_to_rgb(span.get("color"))
        if max(colour) <= _DARK_TEXT:
            return False
        left, top, right, bottom = self._pixels(box)
        if left >= right or top >= bottom:
            return False
        at = top * self._pixmap.stride + left * self._pixmap.n
        place = bytes(self._pixmap.samples[at : at + 3])
        return bool(
            max(abs(ours - theirs) for ours, theirs in zip(colour, place)) <= _UNSEEN_CONTRAST
        )

    def _is_blank(self, box: _Box) -> bool:
        """Whether the drawn page has one colour there, as far as a reader can tell.

        The small drawing decides first; thin strokes are pale in it, so a sharp one confirms."""
        contrast = self._contrast(box)
        if contrast is None or contrast > _UNSEEN_CONTRAST:
            return False
        turned = self._turned(box)
        sharp = self._page.get_pixmap(
            dpi=whole_page_dpi(self._page.rect.width, self._page.rect.height, _SHARP_DPI),
            clip=turned,
            alpha=False,
        )
        return _spread(sharp, (0, 0, sharp.width, sharp.height)) <= _UNSEEN_CONTRAST

    def _turned(self, box: _Box) -> _Box:
        """Text boxes are given for the page before it is turned; the pixels are those after."""
        a, b, c, d, e, f = self._page.rotation_matrix
        xs = [a * x + c * y + e for x in box[::2] for y in box[1::2]]
        ys = [b * x + d * y + f for x in box[::2] for y in box[1::2]]
        return (min(xs), min(ys), max(xs), max(ys))

    def _pixels(self, box: _Box) -> Tuple[int, int, int, int]:
        """The pixels of the small drawing under ``box``."""
        left, top, right, bottom = (
            side * _BACKGROUND_SAMPLE_DPI / 72.0 for side in self._turned(box)
        )
        return (
            max(0, math.floor(left)),
            max(0, math.floor(top)),
            min(self._pixmap.width, math.ceil(right)),
            min(self._pixmap.height, math.ceil(bottom)),
        )

    def _contrast(self, box: _Box) -> Optional[int]:
        """The largest difference of colour under ``box``; None outside the page."""
        left, top, right, bottom = area = self._pixels(box)
        return None if left >= right or top >= bottom else _spread(self._pixmap, area)


def _hidden_test(page: Any) -> Callable[[Any], bool]:
    """The test for text of ``page`` that is certainly invisible; a page that cannot be drawn has none."""
    drawn: List[_DrawnPage] = []
    unreadable = False

    def hides(span: Any) -> bool:
        nonlocal unreadable
        if unreadable:
            return False
        try:
            if not drawn:
                drawn.append(_DrawnPage(page))
            return drawn[0].hides(span)
        except Exception as exc:
            logger.warning(
                "A page could not be drawn, all its text is kept (%s)", type(exc).__name__
            )
            unreadable = True
            return False

    return hides


def _span_text(span: Any) -> str:
    return "".join(char["c"] for char in span.get("chars") or [])


def text_a_reader_sees(page: Any) -> str:
    """The page's own text as ``get_text("text")`` gives it, without text that is certainly invisible."""
    text: str = page.get_text("text")
    if not text.strip():
        return text
    # The bytes of the pictures are not needed, and a scan has many.
    raw = page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)
    hides = _hidden_test(page)
    lines = [line for block in raw["blocks"] for line in block.get("lines", [])]
    if not any(hides(span) for line in lines for span in line["spans"]):
        return text
    seen = (
        "".join(_span_text(span) for span in line["spans"] if not hides(span)) for line in lines
    )
    return "".join(f"{line}\n" for line in seen if line)
