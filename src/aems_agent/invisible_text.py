# SPDX-License-Identifier: AGPL-3.0-or-later

"""A typed page is bundled with the words AEMS grades when it reads the file itself.

The same rule and the same thresholds as get_page_text_excluding_invisible in AEMS's
pdf/invisible_text.py (release 17); a change there belongs here too. Two things are left out.

Words in the colour of what is behind them: white ones wherever they stand, and black ones on
black. A black or white word that is drawn in clear contrast to the colour beside its letters is
kept: a bold heading, the white header of a coloured table row.

Words that cannot be seen on the drawn page: in the invisible mode or almost without opacity, in
the colour of what is behind them, under opaque boxes or a blank picture, or in type too small to
read. The text layer of a scan is written in the same ways, so nothing that touches a picture with
ink, no invisible text of a scanned page, and nothing with ink in its place is left out for that.
"""

import logging
import math
from functools import cached_property
from typing import Any, Callable, List, Optional, Tuple

import fitz

from aems_agent.scan_text_layer import _UNSEEN_ALPHA, whole_page_dpi

logger = logging.getLogger(__name__)

# The colour number of a span is 0xRRGGBB. Near-white: every part at least the first number.
# Near-black: every part at most the second.
_RGB_HIGH = 250
_RGB_LOW = 5
# The largest difference of one part, or of the brightness, that counts as no contrast.
_CONTRAST_THRESHOLD = 18
# Type smaller than this is a speck. Labels in a scaled figure are 2 pt and more.
_SPECK_FONT_SIZE = 1.0
# A font of bitmap letters can say a size of 0.1 and draw letters of 7 pt, so the letters must be small
# too. The box of a letter is up to twice the font size.
_SPECK_LETTER_BOX = 2.0
# Below this size a whole sentence is hidden as well; a short label can be an index in a small figure.
_SMALL_FONT_SIZE = 2.0
_SENTENCE_LETTERS = 20
# Of 255: a difference in colour that no reader sees.
_UNSEEN_CONTRAST = 20
# Darker text than this is not compared with its background, so an ordinary page need not be drawn.
_DARK_TEXT = 60
# A picture that covers this share of the page is a scan when invisible text lies on it.
_SCAN_SHARE = 0.25
# Of 255: black or white words that differ this much from what is beside them are read by everybody.
_SEEN_CONTRAST = 50
# A thin stroke is paler than its colour.
_INK_CONTRAST = 80
# The middle part of a line's height. A paper gap between slanting letters is seen in it from top to
# bottom, and a thin line through the text does not fill it.
_LETTER_BAND = 0.2
# On a coloured ground at least 72 % of the letters' boxes has the other colour, also in heavy bold type.
# The strokes of an ordinary line or of a drawing fill at most half of them.
_GROUND_SHARE = 0.55
# More areas over one text than this are not compared; the text then stays.
_MAX_COVERS = 64
# The small drawing, and one sharp enough to show the strokes of small type.
_BACKGROUND_SAMPLE_DPI = 36
_SHARP_DPI = 200
# The letters of a page without the bytes of its pictures: they are not needed, and a scan has many.
_LETTERS = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES

_Box = Tuple[float, float, float, float]
_Colour = Tuple[int, int, int]


def color_to_rgb(color: Optional[int]) -> _Colour:
    """The colour number of a span (0xRRGGBB) as (r, g, b), each 0-255."""
    number = int(color or 0) & 0xFFFFFF
    return ((number >> 16) & 0xFF, (number >> 8) & 0xFF, number & 0xFF)


def _luminance(rgb: _Colour) -> float:
    """The brightness a reader sees."""
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _page_dpi(page: Any, dpi: int) -> int:
    return whole_page_dpi(page.rect.width, page.rect.height, dpi)


def _extract_span_bbox(span: Any) -> Optional[_Box]:
    box = span.get("bbox")
    return (float(box[0]), float(box[1]), float(box[2]), float(box[3])) if box else None


def _build_background_sampler(page: Any) -> Optional[Callable[[_Box], Optional[_Colour]]]:
    """The colour of the small drawing in the middle of a box; None for a page that cannot be drawn."""
    try:
        pix = page.get_pixmap(dpi=_page_dpi(page, _BACKGROUND_SAMPLE_DPI), alpha=False)
        width, height, channels, samples = pix.width, pix.height, pix.n, pix.samples
        page_w, page_h = float(page.rect.width), float(page.rect.height)
        if width <= 0 or height <= 0 or channels < 3 or not samples or page_w <= 0 or page_h <= 0:
            return None
    except Exception:
        return None

    def sample(bbox: _Box) -> Optional[_Colour]:
        x0, y0, x1, y1 = bbox
        cx = max(0.0, min(page_w, (x0 + x1) / 2.0))
        cy = max(0.0, min(page_h, (y0 + y1) / 2.0))
        px = max(0, min(width - 1, int((cx / page_w) * (width - 1))))
        py = max(0, min(height - 1, int((cy / page_h) * (height - 1))))
        idx = (py * width + px) * channels
        return (samples[idx], samples[idx + 1], samples[idx + 2])

    return sample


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


def _turned(page: Any, box: _Box) -> _Box:
    """Text boxes are given for the page before it is turned; the pixels are those after."""
    a, b, c, d, e, f = page.rotation_matrix
    xs = [a * x + c * y + e for x in box[::2] for y in box[1::2]]
    ys = [b * x + d * y + f for x in box[::2] for y in box[1::2]]
    return (min(xs), min(ys), max(xs), max(ys))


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

    def is_off_pictures(self, box: _Box) -> bool:
        """Whether ``box`` is beside the pictures of a page that is no scan and no large photo."""
        return not self._mostly_pictures and not any(
            _touches(box, picture) for _at, picture in self._pictures
        )

    def shows(self, span: Any, upright: bool) -> bool:
        """Whether black or white letters are drawn with another colour beside them. In doubt not.

        The colour is looked for beside the letters, not under them: there it is their own ink. It
        does not count where another text stands, whose strokes would pass for a coloured ground, and it
        must fill most of the place, which the lines of a drawing do not. One letter may lean over the
        next, but not two in a row: then a part of the text is not seen.
        """
        box = _extract_span_bbox(span)
        if box is None or not self.is_off_pictures(box) or not self._contrast(box):
            return False
        ink = _luminance(color_to_rgb(span.get("color")))
        chars = [char for char in span.get("chars") or [] if char["c"].strip()]
        letters = [char for char in chars if char["c"].isalnum()] or chars
        if self._other_share([letter["bbox"] for letter in letters], ink) < _GROUND_SHARE:
            return False
        others = self._other_ink(box, ink)
        seen = [self._stands_out(letter["bbox"], ink, upright, others) for letter in letters]
        return any(seen) and all(one or other for one, other in zip(seen, seen[1:]))

    @cached_property
    def _grey(self) -> Tuple[Any, bytes]:
        dpi = _page_dpi(self._page, _SHARP_DPI)
        pixmap = self._page.get_pixmap(dpi=dpi, colorspace="gray", alpha=False)
        return pixmap, pixmap.samples

    def _other_share(self, boxes: List[_Box], ink: float) -> float:
        """How much of the boxes is drawn in another colour than the ink."""
        pixmap, samples = self._grey
        scale = pixmap.width / self._page.rect.width
        is_other = bytes(abs(value - ink) >= _SEEN_CONTRAST for value in range(256))
        other = total = 0
        for box in boxes:
            left, top, right, bottom = (max(0, round(x * scale)) for x in _turned(self._page, box))
            for start in range(top * pixmap.stride, bottom * pixmap.stride, pixmap.stride):
                row = samples[start + left : start + min(right, pixmap.width)]
                other += row.translate(is_other).count(1)
                total += len(row)
        return other / max(total, 1)

    @cached_property
    def _inked_letters(self) -> List[Tuple[float, _Box]]:
        """Every letter that the page draws, with the brightness of its ink."""
        return [
            (_luminance(color_to_rgb(span.get("color"))), char["bbox"])
            for block in self._page.get_text("rawdict", flags=_LETTERS)["blocks"]
            for line in block.get("lines") or []
            for span in line["spans"]
            if span.get("alpha", 255) > 0
            for char in span["chars"]
        ]

    def _other_ink(self, box: _Box, ink: float) -> List[_Box]:
        """The letters in another colour that touch ``box``."""
        return [
            letter
            for colour, letter in self._inked_letters
            if abs(colour - ink) > _UNSEEN_CONTRAST and _touches(box, letter)
        ]

    def _stands_out(self, letter: _Box, ink: float, upright: bool, others: List[_Box]) -> bool:
        pixmap, samples = self._grey
        left, top, right, bottom = letter
        margin = (1 - _LETTER_BAND) / 2
        if upright:
            top, bottom = (top + margin * (bottom - top), bottom - margin * (bottom - top))
        else:
            left, right = (left + margin * (right - left), right - margin * (right - left))
        scale = pixmap.width / self._page.rect.width
        box = _turned(self._page, (left, top, right, bottom))
        x0, y0, x1, y1 = (side * scale for side in box)
        # One pixel more along the line: the paper beside a letter can start at the edge of its box.
        lies = upright != (self._page.rotation % 180 == 90)
        columns = range(max(0, math.floor(x0) - lies), min(pixmap.width, math.ceil(x1) + lies))
        lines = range(max(0, math.floor(y0) - (not lies)), math.ceil(y1) + (not lies))
        rows = [
            [abs(samples[y * pixmap.stride + x] - ink) for x in columns]
            for y in lines
            if y < pixmap.height
        ]
        across = list(zip(*rows)) if lies else rows
        if not any(min(line, default=255) < _INK_CONTRAST for line in across):
            return False
        # The other letters in pixels along the line, with one more on each side for their soft edges.
        side = 0 if lies else 1
        taken = [
            (math.floor(other[side] * scale) - 1, math.ceil(other[side + 2] * scale) + 1)
            for other in (_turned(self._page, one) for one in others)
            if _touches(other, box)
        ]
        first = columns.start if lies else lines.start
        return any(
            min(line) >= _SEEN_CONTRAST and not any(start <= at < end for start, end in taken)
            for at, line in enumerate(across, first)
        )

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
        turned = _turned(self._page, box)
        sharp = self._page.get_pixmap(
            dpi=_page_dpi(self._page, _SHARP_DPI), clip=turned, alpha=False
        )
        return _spread(sharp, (0, 0, sharp.width, sharp.height)) <= _UNSEEN_CONTRAST

    def _pixels(self, box: _Box) -> Tuple[int, int, int, int]:
        """The pixels of the small drawing under ``box``."""
        left, top, right, bottom = (
            side * _BACKGROUND_SAMPLE_DPI / 72.0 for side in _turned(self._page, box)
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


class _Look:
    """The questions about text of a page. One that cannot be drawn answers each with "no".

    What the page draws is read when its first text asks for it: a scan without a text layer never does.
    """

    def __init__(self, page: Any) -> None:
        self._page = page
        self._drawn: Optional[_DrawnPage] = None
        self._unreadable = False

    def _ask(self, question: Callable[[_DrawnPage], bool]) -> bool:
        if self._unreadable:
            return False
        try:
            self._drawn = self._drawn or _DrawnPage(self._page)
            return question(self._drawn)
        except Exception as exc:
            logger.warning(
                "A page could not be drawn, its text is read without a look (%s)",
                type(exc).__name__,
            )
            self._unreadable = True
            return False

    def hides(self, span: Any) -> bool:
        """Whether the text is certainly invisible."""
        return self._ask(lambda drawn: drawn.hides(span))

    def shows(self, span: Any, line: Any) -> bool:
        """Whether the black or white text is certainly seen."""
        across, along = line.get("dir") or (1.0, 0.0)
        return self._ask(lambda drawn: drawn.shows(span, abs(across) >= abs(along)))

    def is_off_pictures(self, box: _Box) -> bool:
        return self._ask(lambda drawn: drawn.is_off_pictures(box))


def _span_text(span: Any) -> str:
    text = span.get("text")
    if text is None:
        return "".join(char.get("c", "") for char in span.get("chars") or [])
    return str(text)


def _is_near(colour: _Colour, *, white: bool) -> bool:
    return min(colour) >= _RGB_HIGH if white else max(colour) <= _RGB_LOW


def is_invisible_span(span: Any, background_rgb: Optional[_Colour] = None) -> bool:
    """Whether the text has the colour of ``background_rgb``, or almost.

    Without a background only near-white text counts, so that ordinary black text stays.
    """
    color = span.get("color")
    if color is None:
        return False
    text_rgb = color_to_rgb(color)
    if background_rgb is None:
        return _is_near(text_rgb, white=True)
    channel_delta = max(abs(ours - theirs) for ours, theirs in zip(text_rgb, background_rgb))
    luminance_delta = abs(_luminance(text_rgb) - _luminance(background_rgb))
    if channel_delta <= _CONTRAST_THRESHOLD or luminance_delta <= float(_CONTRAST_THRESHOLD):
        return True
    return any(
        _is_near(text_rgb, white=white) and _is_near(background_rgb, white=white)
        for white in (True, False)
    )


def _left_out_test(page: Any) -> Callable[[Any, Any], bool]:
    """The test AEMS puts to every span of a line of ``page``: whether its text is not graded."""
    look = _Look(page)
    sample_background: Optional[Callable[[_Box], Optional[_Colour]]] = None

    def behind(span: Any) -> Optional[_Colour]:
        """The colour behind black text. Other text is judged by its own colour alone."""
        nonlocal sample_background
        if span.get("color") is None or not _is_near(color_to_rgb(span["color"]), white=False):
            return None
        sample_background = sample_background or _build_background_sampler(page)
        box = _extract_span_bbox(span)
        if sample_background is None or box is None:
            return None
        if page.rotation and look.is_off_pictures(box):
            box = _turned(page, box)
        return sample_background(box)

    def left_out(span: Any, line: Any) -> bool:
        if is_invisible_span(span, behind(span)) and not look.shows(span, line):
            return True
        return look.hides(span)

    return left_out


def text_a_reader_sees(page: Any) -> str:
    """The page's own text as ``get_text("text")`` gives it, without the words AEMS does not grade."""
    text: str = page.get_text("text")
    if not text.strip():
        return text
    raw = page.get_text("rawdict", flags=_LETTERS)
    left_out = _left_out_test(page)
    lines = [line for block in raw["blocks"] for line in block.get("lines", [])]
    kept = [[span for span in line["spans"] if not left_out(span, line)] for line in lines]
    if sum(map(len, kept)) == sum(len(line["spans"]) for line in lines):
        return text
    seen = ("".join(_span_text(span) for span in spans) for spans in kept)
    return "".join(f"{line}\n" for line in seen if line)
