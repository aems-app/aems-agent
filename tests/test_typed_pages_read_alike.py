"""The server and the desktop agent read the same words on the same typed pages.

AEMS has the rule in ``aems.pdf.invisible_text``; the agent has its own copy. Both repositories hold this test and
the same ``typed_pages_read_alike.json``: the words each of the pages below must give, as a count
and a digest. A change of the rule on one side only fails here or there.

To write the file again after a change of the rule on both sides, run this file as a script.
"""

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests import test_the_look_at_a_drawn_page as look
from tests import test_typed_page_read_as_the_server as words
from tests import test_white_words_under_later_paint_stay_out as paint
from tests import test_words_beside_a_large_figure_are_read as figure

GOLDEN = Path(__file__).with_name("typed_pages_read_alike.json")
Page = Callable[[], Any]


def _pages() -> dict[str, Page]:
    pages: dict[str, Page] = {}
    for rotation in (0, 90):
        for kind, draws in (("seen", words.SEEN), ("hidden", words.HIDDEN)):
            for name, draw in draws.items():
                pages[f"{kind}: {name}, turned {rotation}"] = (
                    lambda d=draw, r=rotation: words._page(d, r)
                )
        for name, over in paint.OVER.items():
            pages[f"under {name}, turned {rotation}"] = lambda o=over, r=rotation: words._page(
                lambda page: (words._write(page, words._WHITE), o(page)), r
            )
        for name, draw in paint.SEEN_WITH_LATER_PAINT.items():
            pages[f"with {name}, turned {rotation}"] = lambda d=draw, r=rotation: words._page(d, r)
        for share in (0.24, 0.26, 0.4, 0.6):
            pages[f"report, figure on {share}, turned {rotation}"] = (
                lambda s=share, r=rotation: words._page(figure._report_page(s), r)
            )
            for name, how in figure.SCANNER_TEXT.items():
                pages[f"sheet on {share}, text {name}, turned {rotation}"] = (
                    lambda s=share, h=how, r=rotation: words._page(
                        figure._sheet_with_margins(s, h), r
                    )
                )
        for unit in (2, 0.5):
            pages[f"unit {unit}, white on a bar, turned {rotation}"] = (
                lambda u=unit, r=rotation: look._page(words.SEEN["table header"], r, u)
            )
            pages[f"unit {unit}, black on black, turned {rotation}"] = (
                lambda u=unit, r=rotation: look._page(words.HIDDEN["black on black"], r, u)
            )
    return pages


PAGES = _pages()


def _said(page: Any) -> dict[str, Any]:
    """The words read on the page, in any order, as their number and a digest."""
    read = sorted(words._read(page).split())
    return {
        "words": len(read),
        "sha256": hashlib.sha256(" ".join(read).encode("utf-8")).hexdigest(),
    }


def test_the_file_names_exactly_these_pages() -> None:
    assert sorted(json.loads(GOLDEN.read_text(encoding="utf-8"))) == sorted(PAGES)


@pytest.mark.parametrize("name", PAGES)
def test_a_page_gives_the_words_both_sides_agreed_on(name: str) -> None:
    assert _said(PAGES[name]()) == json.loads(GOLDEN.read_text(encoding="utf-8"))[name]


if __name__ == "__main__":
    told = {name: _said(page()) for name, page in sorted(PAGES.items())}
    Path(sys.argv[1]).write_text(json.dumps(told, indent=1) + "\n", encoding="utf-8", newline="\n")
