# SPDX-License-Identifier: AGPL-3.0-or-later

"""Classify an opened PDF using the same rules as AEMS's pdf/integrity.py."""

import re
from typing import Literal

import fitz

PdfIntegrity = Literal["cut_off", "unreadable", "password"]


def document_integrity(
    document: fitz.Document,
    suffix: str,
    content: bytes,
) -> PdfIntegrity | None:
    """Return a hold code for a document opened from the supplied bytes."""
    if document.needs_pass:
        return "password"
    # MuPDF opens a saved login page as a document of one page. A photo is fine.
    if (suffix.lower() == ".pdf" and document.is_reflowable) or not document.page_count:
        return "unreadable"
    if not document.is_pdf:
        return None
    if _last_update_is_cut_off(content):
        return "cut_off"
    if not document.is_repaired:
        return None
    return None if _pages_are_there(document) and _last_object_is_finished(content) else "cut_off"


def _pages_are_there(document: fitz.Document) -> bool:
    """Whether every page renders, with the text and the images it refers to."""
    try:
        for page in document:
            page.get_pixmap(dpi=18)
            parts = [*page.get_contents(), *_drawn_objects(document, page)]
            if not all(document.xref_is_stream(part) for part in parts):
                return False
    except Exception:
        return False
    return True


def _drawn_objects(document: fitz.Document, page: fitz.Page) -> list[int]:
    """The images and forms a page refers to; ``get_images`` leaves out the missing ones."""
    kind, value = document.xref_get_key(page.xref, "Resources/XObject")
    if kind == "xref":
        value = document.xref_object(int(value.split()[0]))
    return [int(number) for number in re.findall(r"(\d+) \d+ R", value)]


def _last_object_is_finished(content: bytes) -> bool:
    begun = [match.start() for match in re.finditer(rb"\d\s+\d+\s+obj\b", content)]
    return not begun or begun[-1] <= content.rfind(b"endobj")


_OBJECT_BEGIN = re.compile(rb"(?:^|(?<=\s))\d{1,10}\s{1,9}\d{1,5}\s{1,9}obj\b")
# What can stand behind it: a value, a comment, or the end of the bytes, also inside a word.
_WORDS = (b"true", b"false", b"null", b"endobj")


def _begins_an_object(content: bytes, header: re.Match[bytes]) -> bool:
    """Whether the header begins its line and a value follows, unlike "see 1 0 obj for details"."""
    if content[: header.start()].rpartition(b"\n")[2].rpartition(b"\r")[2].strip():
        return False
    value = content[header.end() :].lstrip()[:6]
    return (
        not value
        or value[:1] in b"<[(/+-.%0123456789"
        or any(value.startswith(word) or word.startswith(value) for word in _WORDS)
    )


def _last_update_is_cut_off(content: bytes) -> bool:
    """Whether objects follow the last end marker without the index that makes them count.

    Each version of a PDF is written behind the one before it and closes with ``startxref``, a
    number and ``%%EOF``. Other bytes behind a whole file (blanks, zeros, a mail) hold no object.
    A cut in the blank or comment line before the first object is not seen: a whole file can end so.
    """
    end = content.rfind(b"%%EOF")
    if end < 0:
        return False  # not one complete version: the other checks tell
    update = content[end + len(b"%%EOF") :]
    begun = list(_OBJECT_BEGIN.finditer(update))
    return any(_begins_an_object(update, header) for header in begun) and not re.search(
        rb"startxref\s+\d", update[begun[-1].end() :]
    )
