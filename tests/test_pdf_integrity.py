"""Regression cases for grading damaged PDFs and identifying the exact source bytes.

The generated cases in integrity_cases() are also the server parity corpus.
"""

import json
import os
from hashlib import sha256
from pathlib import Path

import pytest

from aems_agent.grading_bundle import generate_bundle, get_cache_key, get_cache_path
from tests.pdf_integrity_cases import integrity_cases


@pytest.mark.parametrize(
    "content, expected",
    [pytest.param(content, expected, id=name) for name, content, expected in integrity_cases()],
)
def test_classifies_snapshot_before_page_limit(
    tmp_path: Path,
    content: bytes,
    expected: str | None,
) -> None:
    """A missing page beyond the render limit must still hold the submission."""
    path = tmp_path / "answer.pdf"
    path.write_bytes(content)
    bundle = generate_bundle(path, max_pages=1)

    assert bundle.get("source_pdf_integrity") == expected
    assert len(bundle["pages"]) == (1 if expected is None else 0)
    assert bundle.get("source_pdf_sha256") == sha256(content).hexdigest()


def test_renders_the_snapshot_even_if_path_is_replaced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A file replacement after the read must neither change the render nor its digest."""
    content = integrity_cases()[0][1]
    path = tmp_path / "answer.pdf"
    path.write_bytes(content)
    original_read = Path.read_bytes

    def replace_after_read(target: Path) -> bytes:
        snapshot = original_read(target)
        if target == path:
            target.write_bytes(b"replacement")
        return snapshot

    monkeypatch.setattr(Path, "read_bytes", replace_after_read)
    bundle = generate_bundle(path, strategy="multimodal", dpi=72, max_pages=1)

    assert path.read_text() == "replacement"
    assert bundle.get("source_pdf_sha256") == sha256(content).hexdigest()
    assert "First answer" in bundle["pages"][0]["text"]
    assert bundle["pages"][0]["image_base64"]


def test_cache_misses_for_replacement_with_same_size_and_mtime(tmp_path: Path) -> None:
    """Two files with matching metadata can have different grading inputs."""
    content = integrity_cases()[0][1]
    path = tmp_path / "answer.pdf"
    path.write_bytes(content)
    cache_dir = tmp_path / "cache"
    generate_bundle(path, cache_dir=cache_dir)

    stat = path.stat()
    replacement = content.replace(b"%PDF", b"junk", 1)
    assert len(replacement) == len(content)
    path.write_bytes(replacement)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert path.stat().st_mtime_ns == stat.st_mtime_ns
    bundle = generate_bundle(path, cache_dir=cache_dir)

    assert bundle.get("source_pdf_sha256") == sha256(replacement).hexdigest()


def test_read_failure_reports_unreadable_without_digest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A present file whose bytes cannot be read has no digest to report."""
    path = tmp_path / "answer.pdf"
    path.touch()

    def denied(target: Path) -> bytes:
        raise PermissionError("test read denied")

    monkeypatch.setattr(Path, "read_bytes", denied)
    bundle = generate_bundle(path)

    assert bundle.get("source_pdf_integrity") == "unreadable"
    assert bundle["pages"] == []
    assert "source_pdf_sha256" not in bundle


def test_cache_entry_with_wrong_digest_is_regenerated(tmp_path: Path) -> None:
    """A cache entry must agree with the snapshot even at the expected cache path."""
    content = integrity_cases()[0][1]
    path = tmp_path / "answer.pdf"
    path.write_bytes(content)
    cache_dir = tmp_path / "cache"
    key = get_cache_key(path, "text_only", 150, None)
    cached_path = get_cache_path(cache_dir, key, "text_only", 150, None)
    cache_dir.mkdir()
    cached_path.write_text(json.dumps({"source_pdf_sha256": "0" * 64, "pages": []}))

    bundle = generate_bundle(path, cache_dir=cache_dir)

    assert bundle.get("source_pdf_sha256") == sha256(content).hexdigest()
    assert len(bundle["pages"]) == 2
