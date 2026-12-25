"""A page is rendered for AEMS at the size the server renders the same page.

The server keeps the longest side of a whole page within 10 000 px (AEMS pdf/region_render.py
``page_dpi``). A phone scan stored with its pixel size as its page size is far longer at 300 dpi.
"""

import base64
from io import BytesIO
from pathlib import Path

import fitz  # PyMuPDF
import pytest
from PIL import Image

from aems_agent.grading_bundle import _safe_render_dpi, generate_bundle


@pytest.mark.parametrize(
    ("width", "height", "dpi", "expected"),
    [
        (3024, 4032, 300, 178),  # a phone photo with its pixel size as its page size
        (4032, 3024, 300, 178),  # the same sheet lying on its side
        (2480, 3508, 300, 205),  # an A4 scan at 300 dpi stored the same way
        (3024, 4032, 150, 150),
        (595, 842, 300, 300),
        (842, 1191, 600, 600),
        (2400, 2400, 300, 300),  # exactly the limit
    ],
)
def test_a_page_is_rendered_no_longer_than_the_server_renders_it(
    width: float, height: float, dpi: int, expected: int
) -> None:
    assert _safe_render_dpi(width, height, dpi) == expected


def test_the_picture_of_a_phone_scan_has_the_size_the_server_gives_it(tmp_path: Path) -> None:
    source = tmp_path / "phone.pdf"
    with fitz.open() as document:
        document.new_page(width=3024, height=4032)
        document.save(source)

    page = generate_bundle(source, strategy="multimodal", dpi=300)["pages"][0]

    with Image.open(BytesIO(base64.b64decode(page["image_base64"]))) as picture:
        assert picture.size == (7476, 9968)
    assert (page["width"], page["height"]) == (3024, 4032)
