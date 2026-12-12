"""A resubmission of the same byte size must not be skipped as already downloaded.

Defect class (1212-AGENT-SAME-SIZE-RESUBMISSION): the idempotency check in
``download_submissions`` compared only the file size. A student who resubmits
a PDF of exactly the same size as the first attempt kept the OLD file on the
teacher's machine, so the new attempt was graded on the old pages.

The fix records the Canvas attempt next to the PDF (``submission.attempt``)
and skips only when the manifest's attempt is the recorded one.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from tests.test_canvas_download import _make_manifest, _stream_client

OLD = b"%PDF-1.4 attempt one pages AAAA"
NEW = b"%PDF-1.4 attempt two pages BBBB"
assert len(OLD) == len(NEW)


def _existing(tmp_path: Path, content: bytes = OLD, sidecar: str | None = None) -> Path:
    pdf_dir = tmp_path / "100" / "1001"
    pdf_dir.mkdir(parents=True)
    (pdf_dir / "submission.pdf").write_bytes(content)
    if sidecar is not None:
        (pdf_dir / "submission.attempt").write_text(sidecar, encoding="ascii")
    return pdf_dir


def _manifest(attempt: int | None, expected_size: int | None = len(NEW)) -> dict:
    manifest = _make_manifest()
    sub = manifest["submissions"][0]
    if expected_size is not None:
        sub["expected_size"] = expected_size
    if attempt is not None:
        sub["attempt"] = attempt
    return manifest


async def _run(manifest: dict, tmp_path: Path, client: AsyncMock) -> list:
    from aems_agent.canvas_download import download_submissions

    return await download_submissions(manifest=manifest, storage_path=tmp_path, http_client=client)


@pytest.mark.asyncio
async def test_same_size_newer_attempt_without_record_is_downloaded(tmp_path: Path) -> None:
    pdf_dir = _existing(tmp_path)
    results = await _run(_manifest(attempt=2), tmp_path, _stream_client(NEW))

    assert results[0].status == "downloaded"
    assert (pdf_dir / "submission.pdf").read_bytes() == NEW
    assert (pdf_dir / "submission.attempt").read_text(encoding="ascii") == "2"


@pytest.mark.asyncio
async def test_same_size_newer_attempt_than_recorded_is_downloaded(tmp_path: Path) -> None:
    pdf_dir = _existing(tmp_path, sidecar="1")
    (pdf_dir / "submission_annotated.pdf").write_bytes(b"%PDF-old annotations")

    results = await _run(_manifest(attempt=2), tmp_path, _stream_client(NEW))

    assert results[0].status == "downloaded"
    assert results[0].sha256 == hashlib.sha256(NEW).hexdigest()
    assert (pdf_dir / "submission.pdf").read_bytes() == NEW
    assert (pdf_dir / "submission.attempt").read_text(encoding="ascii") == "2"
    assert not (pdf_dir / "submission_annotated.pdf").exists()


@pytest.mark.asyncio
async def test_recorded_attempt_equal_to_manifest_is_skipped(tmp_path: Path) -> None:
    _existing(tmp_path, content=NEW, sidecar="2")
    client = _stream_client(b"%PDF-should not be fetched")

    results = await _run(_manifest(attempt=2), tmp_path, client)

    assert results[0].status == "skipped"
    assert results[0].sha256 == hashlib.sha256(NEW).hexdigest()
    client.stream.assert_not_called()


@pytest.mark.asyncio
async def test_first_attempt_without_record_keeps_the_size_skip(tmp_path: Path) -> None:
    """A pre-fix download of attempt 1 has no record; it is still the right file."""
    _existing(tmp_path)
    client = _stream_client(b"%PDF-should not be fetched")

    results = await _run(_manifest(attempt=1), tmp_path, client)

    assert results[0].status == "skipped"
    client.stream.assert_not_called()


@pytest.mark.asyncio
async def test_manifest_without_attempt_keeps_the_size_skip(tmp_path: Path) -> None:
    """An older server that sends no attempt keeps the old behaviour."""
    _existing(tmp_path, sidecar="3")
    client = _stream_client(b"%PDF-should not be fetched")

    results = await _run(_manifest(attempt=None), tmp_path, client)

    assert results[0].status == "skipped"
    client.stream.assert_not_called()


@pytest.mark.asyncio
async def test_unreadable_record_is_treated_as_unknown(tmp_path: Path) -> None:
    pdf_dir = _existing(tmp_path, sidecar="not-a-number")

    results = await _run(_manifest(attempt=2), tmp_path, _stream_client(NEW))

    assert results[0].status == "downloaded"
    assert (pdf_dir / "submission.attempt").read_text(encoding="ascii") == "2"


@pytest.mark.asyncio
async def test_newer_attempt_without_expected_size_is_downloaded(tmp_path: Path) -> None:
    """The magic-bytes skip (no expected_size) must not hide a newer attempt either."""
    pdf_dir = _existing(tmp_path, sidecar="1")

    results = await _run(_manifest(attempt=2, expected_size=None), tmp_path, _stream_client(NEW))

    assert results[0].status == "downloaded"
    assert (pdf_dir / "submission.pdf").read_bytes() == NEW


@pytest.mark.asyncio
async def test_download_without_attempt_writes_no_record(tmp_path: Path) -> None:
    results = await _run(_manifest(attempt=None, expected_size=None), tmp_path, _stream_client(NEW))

    assert results[0].status == "downloaded"
    assert not (tmp_path / "100" / "1001" / "submission.attempt").exists()


@pytest.mark.asyncio
async def test_non_integer_manifest_attempt_is_ignored(tmp_path: Path) -> None:
    """A malformed attempt from the server never forces or blocks a download."""
    _existing(tmp_path)
    client = _stream_client(b"%PDF-should not be fetched")

    results = await _run(_manifest(attempt="two"), tmp_path, client)  # type: ignore[arg-type]

    assert results[0].status == "skipped"
    client.stream.assert_not_called()


@pytest.mark.asyncio
async def test_download_without_attempt_drops_a_stale_record(tmp_path: Path) -> None:
    pdf_dir = _existing(tmp_path, content=b"%PDF-short", sidecar="3")

    results = await _run(_manifest(attempt=None), tmp_path, _stream_client(NEW))

    assert results[0].status == "downloaded"
    assert not (pdf_dir / "submission.attempt").exists()


@pytest.mark.asyncio
async def test_a_record_that_cannot_be_written_does_not_fail_the_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_write_text = Path.write_text

    def refuse_record(self: Path, *args: object, **kwargs: object) -> int:
        if self.name == "submission.attempt":
            raise PermissionError("locked")
        return real_write_text(self, *args, **kwargs)  # type: ignore[arg-type]

    results_dir = tmp_path
    monkeypatch.setattr(Path, "write_text", refuse_record)
    results = await _run(_manifest(attempt=2), results_dir, _stream_client(NEW))

    assert results[0].status == "downloaded"
    assert (tmp_path / "100" / "1001" / "submission.pdf").read_bytes() == NEW
    assert not (tmp_path / "100" / "1001" / "submission.attempt").exists()


@pytest.mark.asyncio
async def test_identical_bytes_at_a_newer_attempt_keep_the_annotated_pdf(tmp_path: Path) -> None:
    """A pre-record download of attempt 2 is fetched once more but is the same file.

    The teacher's annotated PDF must survive, and the record is written so the
    next job skips without a download.
    """
    pdf_dir = _existing(tmp_path, content=NEW)
    (pdf_dir / "submission_annotated.pdf").write_bytes(b"%PDF-teacher edits")

    results = await _run(_manifest(attempt=2), tmp_path, _stream_client(NEW))

    assert results[0].status == "skipped"
    assert results[0].sha256 == hashlib.sha256(NEW).hexdigest()
    assert (pdf_dir / "submission_annotated.pdf").read_bytes() == b"%PDF-teacher edits"
    assert (pdf_dir / "submission.attempt").read_text(encoding="ascii") == "2"


@pytest.mark.asyncio
async def test_a_record_newer_than_the_manifest_is_never_downgraded(tmp_path: Path) -> None:
    """A manifest built before the newest resubmission must not put old pages back."""
    pdf_dir = _existing(tmp_path, content=NEW, sidecar="3")
    client = _stream_client(OLD)

    results = await _run(_manifest(attempt=2, expected_size=999), tmp_path, client)

    assert results[0].status == "skipped"
    assert (pdf_dir / "submission.pdf").read_bytes() == NEW
    client.stream.assert_not_called()


@pytest.mark.asyncio
async def test_unreadable_record_with_a_first_attempt_keeps_the_size_skip(tmp_path: Path) -> None:
    _existing(tmp_path, sidecar="garbage")
    client = _stream_client(b"%PDF-should not be fetched")

    results = await _run(_manifest(attempt=1), tmp_path, client)

    assert results[0].status == "skipped"
    client.stream.assert_not_called()


@pytest.mark.asyncio
async def test_a_failed_download_keeps_the_old_pdf_and_its_record(tmp_path: Path) -> None:
    pdf_dir = _existing(tmp_path, sidecar="1")

    results = await _run(_manifest(attempt=2), tmp_path, _stream_client(b"<html>no</html>"))

    assert results[0].status == "failed"
    assert (pdf_dir / "submission.pdf").read_bytes() == OLD
    assert (pdf_dir / "submission.attempt").read_text(encoding="ascii") == "1"


@pytest.mark.asyncio
async def test_a_malformed_attempt_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _existing(tmp_path)

    with caplog.at_level("WARNING", logger="aems_agent.canvas_download"):
        await _run(_manifest(attempt="2"), tmp_path, _stream_client(NEW))  # type: ignore[arg-type]

    assert any("attempt" in r.getMessage() for r in caplog.records)


def test_an_uploaded_pdf_drops_the_canvas_attempt_record(
    agent_client, auth_headers: dict, sample_pdf: bytes, tmp_storage_path: Path
) -> None:
    """A PDF stored through the agent did not come from Canvas: no attempt is known."""
    sub_dir = tmp_storage_path / "123" / "456"
    sub_dir.mkdir(parents=True)
    (sub_dir / "submission.attempt").write_text("2", encoding="ascii")

    resp = agent_client.put(
        "/files/123/456",
        content=sample_pdf,
        headers={
            **auth_headers,
            "X-SHA256": hashlib.sha256(sample_pdf).hexdigest(),
            "Content-Type": "application/pdf",
        },
    )

    assert resp.status_code == 200
    assert not (sub_dir / "submission.attempt").exists()


@pytest.mark.asyncio
async def test_a_kept_newer_attempt_is_reported_to_progress(tmp_path: Path) -> None:
    from aems_agent.canvas_download import download_submissions

    _existing(tmp_path, content=NEW, sidecar="3")
    seen: list = []

    await download_submissions(
        manifest=_manifest(attempt=2),
        storage_path=tmp_path,
        http_client=_stream_client(OLD),
        progress_callback=seen.append,
    )

    assert [r.status for r in seen] == ["skipped"]


@pytest.mark.asyncio
async def test_an_unreadable_existing_pdf_is_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the old PDF cannot be hashed, the new attempt is written, not skipped."""
    import aems_agent.canvas_download as cd

    pdf_dir = _existing(tmp_path, sidecar="1")
    real_sha = cd._file_sha256

    def locked(path: Path) -> str:
        if path.name == "submission.pdf" and path.read_bytes() == OLD:
            raise PermissionError("locked")
        return real_sha(path)

    monkeypatch.setattr(cd, "_file_sha256", locked)
    results = await _run(_manifest(attempt=2), tmp_path, _stream_client(NEW))

    assert results[0].status == "downloaded"
    assert (pdf_dir / "submission.pdf").read_bytes() == NEW
