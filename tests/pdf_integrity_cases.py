"""Generated fixtures shared by the Desktop Agent and server integrity checks."""

import fitz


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

    before_xref = healthy[: healthy.rindex(b"\nxref\n")]
    return (
        ("healthy", healthy, None),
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
