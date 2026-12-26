# SPDX-License-Identifier: AGPL-3.0-or-later

"""A typed page is bundled with the words AEMS grades when it reads the file itself.

The same rule and the same thresholds as get_page_text_excluding_invisible in AEMS's
pdf/invisible_text.py (release 18); a change there belongs here too. Two things are left out.

Words in the colour of what is behind them: white ones wherever they stand, and black ones on
black. A black or white word that is drawn in clear contrast to the colour beside its letters is
kept: a bold heading, the white header of a coloured table row. A white word is not kept when
something was painted over its letters after them, and nothing is kept for this on a page that is
the picture of a paper (most of its words lie on its pictures) or where the word touches a picture.

Words that cannot be seen on the drawn page: in the invisible mode or almost without opacity, in
the colour of what is behind them, under opaque boxes or a blank picture, or in type too small to
read. The text layer of a scan is written in the same ways, so nothing that touches a picture with
ink, no invisible text of a scanned page, and nothing with ink in its place is left out for that.
"""

import logging
import math
from functools import cached_property
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

import fitz

from aems_agent.scan_text_layer import _UNSEEN_ALPHA, _turn_of, whole_page_dpi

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
# In points: paint this near the middle part of the letters lies on it in the drawn page.
# The middle half of a letter along its line. The box of the next words begins on the edge of the
# last letter before it. Paint that leaves this half of every letter free fills less of the letters
# than _GROUND_SHARE.
_LETTER_CORE = 0.5
_PAINT_MARGIN = 1.0
# What ``get_texttrace`` calls text that is drawn as an outline.
_OUTLINED = 1
# MuPDF cuts the name of a font at this length. One of drawn shapes (Type 3) without a name of its own
# is called "Type3" and its number.
_FONT_NAME_LENGTH = 31
_DRAWN_SHAPES = "Type3"
# Of the size of its letters: drawn shapes whose drawn box is larger than their letters by more are
# painted far beside them, as a row of blocks is. Shapes that hang over by less count with the boxes
# of their letters: the room is given on every side, and a mark that hangs over to the left of a
# heading would reach the heading on its right.
_FAR_BESIDE = 0.75
# Of the room by which the drawn box of an outline is larger than its letters, the part that is ink.
# The line lies half its width beside the shape of a letter, and MuPDF makes the box ten widths
# larger for sharp corners. A hairline (width 0) gets the box of a line of one point.
_INK_OF_AN_OUTLINE = 0.05
# The small drawing, and one sharp enough to show the strokes of small type.
_BACKGROUND_SAMPLE_DPI = 36
_SHARP_DPI = 200
# The letters of a page without the bytes of its pictures: they are not needed, and a scan has many.
_LETTERS = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES

_Box = Tuple[float, float, float, float]
_Turn = Tuple[float, float, float, float, float, float]
# Paint over letters: where in the drawing order, its place, and the text it is the outline of.
_Paint = Tuple[int, _Box, Optional[int]]


class _Drawing(NamedTuple):
    """A drawn page with its sizes as plain numbers: a pixmap is slow to ask, and the loops ask often."""

    samples: bytes
    width: int
    height: int
    stride: int
    n: int


def _drawing(pixmap: Any) -> _Drawing:
    return _Drawing(pixmap.samples, pixmap.width, pixmap.height, pixmap.stride, pixmap.n)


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


def _turned_by(turn: _Turn, box: _Box) -> _Box:
    a, b, c, d, e, f = turn
    xs = [a * x + c * y + e for x in box[::2] for y in box[1::2]]
    ys = [b * x + d * y + f for x in box[::2] for y in box[1::2]]
    return (min(xs), min(ys), max(xs), max(ys))


def _turned(page: Any, box: _Box) -> _Box:
    """Text boxes are given for the page before it is turned; the pixels are those after."""
    return _turned_by(_turn_of(page), box)


def _middle_part(letter: _Box, upright: bool, share: float = _LETTER_BAND) -> _Box:
    """The part of a letter's box in the middle of the height of its line.

    With ``upright`` turned round it is the part in the middle of the letter's width."""
    left, top, right, bottom = letter
    margin = (1 - share) / 2
    if upright:
        return (left, top + margin * (bottom - top), right, bottom - margin * (bottom - top))
    return (left + margin * (right - left), top, right - margin * (right - left), bottom)


def _core(part: _Box, upright: bool) -> _Box:
    """The middle half of a letter's middle part along the line, and what is close above and below."""
    left, top, right, bottom = _middle_part(part, not upright, _LETTER_CORE)
    if upright:
        return (left, top - _PAINT_MARGIN, right, bottom + _PAINT_MARGIN)
    return (left - _PAINT_MARGIN, top, right + _PAINT_MARGIN, bottom)


def _is_drawn_text(kind: str) -> bool:
    """Whether an entry of the drawing order is text that is drawn: filled, as an outline, or both."""
    return kind.endswith("-text") and kind != "ignore-text"


def _place(origin: Any) -> Tuple[float, float]:
    """Where a letter starts, as the text of a page and its drawing order both name it."""
    return (round(origin[0], 1), round(origin[1], 1))


def _said(texts: List[Any]) -> List[Tuple[int, Tuple[float, float]]]:
    """Each letter of the texts of one step in the drawing order, and where it starts."""
    return [
        (code, _place(origin)) for text in texts for code, _glyph, origin, _box in text["chars"]
    ]


def _cover(covers: List[_Box], box: _Box) -> bool:
    """Whether the areas together cover the whole of ``box``."""
    xs = sorted({box[0], box[2], *(x for c in covers for x in c[::2] if box[0] < x < box[2])})
    ys = sorted({box[1], box[3], *(y for c in covers for y in c[1::2] if box[1] < y < box[3])})
    return all(
        any(_contains(cover, (left, top, right, bottom)) for cover in covers)
        for left, right in zip(xs, xs[1:])
        for top, bottom in zip(ys, ys[1:])
    )


def _spread(drawing: _Drawing, area: Tuple[int, int, int, int]) -> int:
    """The largest difference in one colour channel among the pixels of ``area``, which is not empty."""
    left, top, right, bottom = area
    samples, n, stride = drawing.samples, drawing.n, drawing.stride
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
        # Everything that is painted and is no text.
        self._paints: List[_Paint] = [
            (at, box, None) for at, (kind, box) in enumerate(self._log) if "text" not in kind
        ]
        self._others: Dict[float, List[_Box]] = {}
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
    def _small_dpi(self) -> int:
        """The dots per inch of the small drawing: fewer on a very large page, as for every whole page."""
        return _page_dpi(self._page, _BACKGROUND_SAMPLE_DPI)

    @cached_property
    def _small(self) -> _Drawing:
        return _drawing(self._page.get_pixmap(dpi=self._small_dpi, alpha=False))

    @cached_property
    def _turn(self) -> _Turn:
        return _turn_of(self._page)

    @cached_property
    def _is_sheet(self) -> bool:
        """Whether the page is the picture of a paper: at least half of its words lie on its pictures.

        A scanner writes what it read on the picture of the sheet. The words of a report page lie
        beside its figure, however large the figure is.
        """
        if not self._mostly_pictures:
            return False
        middles = [
            ((left + right) / 2, (top + bottom) / 2)
            for left, top, right, bottom, *_ in self._page.get_text("words")
        ]
        on_pictures = sum(
            any(_contains(picture, (x, y, x, y)) for _at, picture in self._pictures)
            for x, y in middles
        )
        return 2 * on_pictures >= len(middles)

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
        """Whether ``box`` is beside the pictures of a page that is not the picture of a paper."""
        return not any(_touches(box, picture) for _at, picture in self._pictures) and not (
            self._is_sheet
        )

    def shows(self, span: Any, upright: bool) -> bool:
        """Whether black or white letters are drawn with another colour beside them. In doubt not.

        The colour is looked for beside the letters, not under them: there it is their own ink. It
        does not count where another text stands, whose strokes would pass for a coloured ground, and it
        must fill most of the place, which the lines of a drawing do not. One letter may lean over the
        next, but not two in a row: then a part of the text is not seen. What is painted over the
        letters after them is no ground either, and almost clear letters are not seen on any.
        """
        box = _extract_span_bbox(span)
        if (
            box is None
            or span.get("alpha", 255) <= _UNSEEN_ALPHA
            or not self.is_off_pictures(box)
            or not self._contrast(box)
        ):
            return False
        colour = color_to_rgb(span.get("color"))
        ink = _luminance(colour)
        chars = [char for char in span.get("chars") or [] if char["c"].strip()]
        letters = [char for char in chars if char["c"].isalnum()] or chars
        parts = [_middle_part(letter["bbox"], upright) for letter in letters]
        # Dark words under a hatching are seen in its gaps; light ones are not told from the paper.
        if not letters or (
            max(colour) > _DARK_TEXT and self._is_painted_over(letters, parts, upright, ink)
        ):
            return False
        is_other = bytes(abs(value - ink) >= _SEEN_CONTRAST for value in range(256))
        is_ink = bytes(abs(value - ink) < _INK_CONTRAST for value in range(256))
        if self._other_share([letter["bbox"] for letter in letters], is_other) < _GROUND_SHARE:
            return False
        others = self._other_ink(box, ink)
        seen = [self._stands_out(part, upright, others, is_other, is_ink) for part in parts]
        return any(seen) and all(one or other for one, other in zip(seen, seen[1:]))

    @cached_property
    def _drawn_at(self) -> Dict[Tuple[float, float], int]:
        """For the place where a letter starts: where in the drawing order the first one there comes."""
        first: Dict[Tuple[float, float], int] = {}
        for text in self._page.get_texttrace():
            for _code, _glyph, origin, _box in text["chars"]:
                first.setdefault(_place(origin), text["seqno"])
        return first

    @cached_property
    def _drawn_shapes(self) -> set[str]:
        """The names of the fonts of the page whose letters are drawn shapes (Type 3)."""
        names = set()
        for xref, _file, kind, name, *_ in self._page.get_fonts():
            if kind == _DRAWN_SHAPES:
                own = self._page.parent.xref_get_key(xref, "Name")[1] if xref > 0 else ""
                names |= {name[:_FONT_NAME_LENGTH], own.lstrip("/")[:_FONT_NAME_LENGTH]}
        return names - {""}

    def _paints_beside_its_letters(self, text: Any) -> bool:
        """Whether a text is an outline, or its font one of drawn shapes."""
        font = str(text["font"])
        return bool(
            text["type"] == _OUTLINED
            or font.startswith(_DRAWN_SHAPES)
            or font in self._drawn_shapes
        )

    @cached_property
    def _text_paint(self) -> List[Tuple[float, _Paint]]:
        """The letters whose ink is not kept inside their boxes, each with its brightness.

        An outline lies around the shape of a letter, and a font of drawn shapes (Type 3) draws
        what it likes: a row of such letters can be a row of blocks. The box of a letter is made
        from the width and the height its font says, so it is given room from the drawn box of
        its text, which is larger than the letters of that text. Drawn shapes far beside their
        letters get all of it; no ink is outside that. An outline gets the part of it that is
        ink: with all of it a row in bold made with an outline took the white header above it
        out, also with an outline of one point or a hairline. An outline that repeats the text
        drawn just before it, letter for letter, is the outline of that text.
        """
        steps: Dict[int, List[Any]] = {}
        for text in self._page.get_texttrace():
            steps.setdefault(text["seqno"], []).append(text)
        paint: List[Tuple[float, _Paint]] = []
        for at, texts in steps.items():
            boxes = [char[3] for text in texts for char in text["chars"]]
            if not boxes or not any(map(self._paints_beside_its_letters, texts)):
                continue
            left, top, right, bottom = self._log[at][1]
            wider = max(
                0.0, min(box[0] for box in boxes) - left, right - max(box[2] for box in boxes)
            )
            higher = max(
                0.0, min(box[1] for box in boxes) - top, bottom - max(box[3] for box in boxes)
            )
            size = max(max(box[2] - box[0], box[3] - box[1]) for box in boxes)
            if any(text["type"] == _OUTLINED for text in texts):
                wider, higher = _INK_OF_AN_OUTLINE * wider, _INK_OF_AN_OUTLINE * higher
            elif max(wider, higher) <= _FAR_BESIDE * size:
                wider = higher = 0.0
            outline_of = at - 1 if _said(steps.get(at - 1, [])) == _said(texts) else None
            for text in filter(self._paints_beside_its_letters, texts):
                red, green, blue = (round(255 * part) for part in text["color"])
                bright = _luminance((red, green, blue))
                for _code, _glyph, _origin, box in text["chars"]:
                    reach = (box[0] - wider, box[1] - higher, box[2] + wider, box[3] + higher)
                    paint.append((bright, (at, reach, outline_of)))
        return paint

    def _is_painted_over(
        self, letters: List[Any], parts: List[_Box], upright: bool, ink: float
    ) -> bool:
        """Whether something was painted on the middle of a letter after that letter. In doubt it was.

        What is painted there later lies over the letters and is no ground they stand on: the gaps
        of a hatching, the rules of a table, the bars of a chart. A line under the words and the bar
        of the next row lie beside the middle part. Other text is no paint, ``_other_ink`` has it,
        unless it paints beside its letters in another colour than ``ink``: ``_text_paint``.
        Each letter is judged alone, on its own middle half and by its own place in the drawing
        order: a program that paints box, words, box, words along a line puts the next box beside
        the last letter, later than it. The second letter of a ligature has no place of its own in
        the drawing order and takes that of the letter before it.
        """
        area = (
            min(part[0] for part in parts) - _PAINT_MARGIN,
            min(part[1] for part in parts) - _PAINT_MARGIN,
            max(part[2] for part in parts) + _PAINT_MARGIN,
            max(part[3] for part in parts) + _PAINT_MARGIN,
        )
        near = [paint for paint in self._paints if _touches(area, paint[1])]
        near += [
            paint
            for bright, paint in self._text_paint
            if abs(bright - ink) > _UNSEEN_CONTRAST and _touches(area, paint[1])
        ]
        if not near:
            return False
        dates = [self._drawn_at.get(_place(letter["origin"])) for letter in letters]
        drawn = next((date for date in dates if date is not None), None)
        if drawn is None:
            return True
        for part, date in zip(parts, dates):
            drawn = drawn if date is None else date
            core = _core(part, upright)
            if any(
                at > drawn and outline_of != drawn and _touches(core, paint)
                for at, paint, outline_of in near
            ):
                return True
        return False

    @cached_property
    def _sharp(self) -> Tuple[_Drawing, float]:
        """The page in grey, sharp enough for the strokes of small type, and its pixels per point."""
        dpi = _page_dpi(self._page, _SHARP_DPI)
        sharp = _drawing(self._page.get_pixmap(dpi=dpi, colorspace="gray", alpha=False))
        return sharp, sharp.width / float(self._page.rect.width)

    def _other_share(self, boxes: List[_Box], is_other: bytes) -> float:
        """How much of the boxes is drawn in another colour than the ink."""
        (samples, width, _height, stride, _n), scale = self._sharp
        other = total = 0
        for box in boxes:
            left, top, right, bottom = (
                max(0, round(x * scale)) for x in _turned_by(self._turn, box)
            )
            right = min(right, width)
            rows = range(top * stride, bottom * stride, stride)
            place = b"".join(samples[start + left : start + right] for start in rows)
            other += place.translate(is_other).count(1)
            total += len(place)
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
        if ink not in self._others:
            self._others[ink] = [
                letter
                for colour, letter in self._inked_letters
                if abs(colour - ink) > _UNSEEN_CONTRAST
            ]
        return [letter for letter in self._others[ink] if _touches(box, letter)]

    def _stands_out(
        self, part: _Box, upright: bool, others: List[_Box], is_other: bytes, is_ink: bytes
    ) -> bool:
        """Whether the ink is drawn in the middle part of a letter and the ground is seen beside it."""
        (samples, width, height, stride, _n), scale = self._sharp
        box = _turned_by(self._turn, part)
        x0, y0, x1, y1 = (side * scale for side in box)
        # One pixel more along the line: the paper beside a letter can start at the edge of its box.
        lies = upright != (abs(self._turn[1]) > 0.5)
        first = max(0, math.floor(x0) - lies)
        last = max(first, min(width, math.ceil(x1) + lies))
        lines = range(max(0, math.floor(y0) - (not lies)), min(height, math.ceil(y1) + (not lies)))
        rows = [samples[y * stride + first : y * stride + last] for y in lines]
        if not any(1 in row.translate(is_ink) for row in rows):
            return False
        # The other letters in pixels along the line, with one more on each side for their soft edges.
        side = 0 if lies else 1
        taken = [
            (math.floor(other[side] * scale) - 1, math.ceil(other[side + 2] * scale) + 1)
            for other in (_turned_by(self._turn, one) for one in others)
            if _touches(other, box)
        ]
        # Across the line of text: whether every pixel has the other colour.
        ground = (
            enumerate(map(min, zip(*(row.translate(is_other) for row in rows))), first)
            if lies
            else enumerate((0 not in row.translate(is_other) for row in rows), lines.start)
        )
        return any(
            clear and not any(start <= at < end for start, end in taken) for at, clear in ground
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
            if _is_drawn_text(kind) and _touches(box, text)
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
        at = top * self._small.stride + left * self._small.n
        place = bytes(self._small.samples[at : at + 3])
        return bool(
            max(abs(ours - theirs) for ours, theirs in zip(colour, place)) <= _UNSEEN_CONTRAST
        )

    def _is_blank(self, box: _Box) -> bool:
        """Whether the drawn page has one colour there, as far as a reader can tell.

        The small drawing decides first; thin strokes are pale in it, so a sharp one confirms."""
        contrast = self._contrast(box)
        if contrast is None or contrast > _UNSEEN_CONTRAST:
            return False
        turned = _turned_by(self._turn, box)
        sharp = _drawing(
            self._page.get_pixmap(dpi=_page_dpi(self._page, _SHARP_DPI), clip=turned, alpha=False)
        )
        return _spread(sharp, (0, 0, sharp.width, sharp.height)) <= _UNSEEN_CONTRAST

    def _pixels(self, box: _Box) -> Tuple[int, int, int, int]:
        """The pixels of the small drawing under ``box``."""
        left, top, right, bottom = (
            side * self._small_dpi / 72.0 for side in _turned_by(self._turn, box)
        )
        return (
            max(0, math.floor(left)),
            max(0, math.floor(top)),
            min(self._small.width, math.ceil(right)),
            min(self._small.height, math.ceil(bottom)),
        )

    def _contrast(self, box: _Box) -> Optional[int]:
        """The largest difference of colour under ``box``; None outside the page."""
        left, top, right, bottom = area = self._pixels(box)
        return None if left >= right or top >= bottom else _spread(self._small, area)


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

    def is_sheet(self) -> bool:
        return self._ask(lambda drawn: drawn._is_sheet)


def _span_text(span: Any) -> str:
    text = span.get("text")
    if text is None:
        return "".join(char.get("c", "") for char in span.get("chars") or [])
    return str(text)


def is_the_picture_of_a_paper(page: Any) -> bool:
    """Whether the words of the page lie on its pictures as a scanner's do. In doubt they do not."""
    return _Look(page).is_sheet()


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
