"""Generated fixtures shared by the Desktop Agent and server integrity checks."""

import tempfile
from pathlib import Path

import fitz


def _with_added_page(first: bytes) -> bytes:
    """The file after an incremental save: the first version, then the update."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "booklet.pdf"
        path.write_bytes(first)
        with fitz.open(path) as doc:
            doc.new_page().insert_text((72, 100), "The added answer")
            doc.saveIncr()
        return path.read_bytes()


def integrity_cases() -> tuple[tuple[str, bytes, str | None], ...]:
    """Return case names, source bytes, and the expected bundle verdicts."""
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 100), "First answer")
        page = doc.new_page()
        page.insert_text((72, 100), "Second answer")
        healthy = doc.tobytes()
        password = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="example")
        doc.xref_set_key(page.xref, "Contents", "9999 0 R")
        missing_contents = doc.tobytes()
        doc.xref_set_key(page.xref, "Contents", "null")
        resources = doc.get_new_xref()
        doc.update_object(resources, "<< /XObject << /Missing 9999 0 R >> >>")
        doc.xref_set_key(page.xref, "Resources", f"{resources} 0 R")
        missing_xobject = doc.tobytes()
        objects = doc.get_new_xref()
        doc.update_object(objects, "<< /Missing 9999 0 R >>")
        doc.xref_set_key(resources, "XObject", f"{objects} 0 R")
        missing_indirect_xobject = doc.tobytes()

    # A scanner or an editor adds a page behind the whole first version. Cut off there, the file
    # opens as the first version, without a repair and without the added answer.
    updated = _with_added_page(healthy)
    added = updated[len(healthy) :]
    first_object_begun = len(healthy) + added.index(b" obj") + len(b" obj")
    before_xref = healthy[: healthy.rindex(b"\nxref\n")]
    return (
        ("healthy", healthy, None),
        ("complete-update", updated, None),
        ("cut-update-first-object", updated[:first_object_begun], "cut_off"),
        ("cut-update-last-object", updated[: updated.rindex(b"endobj") + 6], "cut_off"),
        ("cut-update-before-its-index", updated[: updated.rindex(b"startxref")], "cut_off"),
        ("mail-behind-the-end", healthy + b"\r\n--boundary--\r\n" + bytes(64), None),
        # They open only under their .pdf name, as the server opens them.
        ("mail-before-the-header", b"X-Mail: y\r\n" * 460 + healthy, None),
        ("no-header-line", healthy.split(b"\n", 1)[1], None),
        # Words behind a whole file that name an object are no object: the server grades these.
        ("words-naming-an-object", healthy + b"\nsee 1 0 obj for details\n", None),
        (
            "report-naming-two-objects",
            healthy + b"\nScan report:\n1 0 obj for details, 2 0 obj was read\n",
            None,
        ),
        ("words-behind-an-object-number", healthy + b"\n7 0 obj lives here\n", None),
        ("object-begun-behind-the-end", healthy + b"\n99 0 obj\n<<", "cut_off"),
        ("object-number-behind-the-end", healthy + b"\n99 0 obj", "cut_off"),
        ("object-word-cut-behind-the-end", healthy + b"\n99 0 obj\ntru", "cut_off"),
        (
            "object-behind-words-naming-one",
            healthy + b"\nsee 1 0 obj for details\n99 0 obj\n<< >>\nendobj\n",
            "cut_off",
        ),
        ("repaired", before_xref, None),
        ("unfinished-object", before_xref[: before_xref.rindex(b"endobj")], "cut_off"),
        (
            "lost-second-page-content",
            missing_contents[: missing_contents.rindex(b"\nxref\n")],
            "cut_off",
        ),
        (
            "lost-second-page-xobject",
            missing_xobject[: missing_xobject.rindex(b"\nxref\n")],
            "cut_off",
        ),
        (
            "lost-indirect-xobject",
            missing_indirect_xobject[: missing_indirect_xobject.rindex(b"\nxref\n")],
            "cut_off",
        ),
        ("garbage", b"no PDF here", "unreadable"),
        ("empty", b"", "unreadable"),
        ("html-login", b"<html><body>Sign in</body></html>", "unreadable"),
        ("password", password, "password"),
    )
