import zipfile
from pathlib import Path

import pytest

from sow_generator.knowledge.validation import FileValidationError, ensure_within, validate_source_file

from .conftest import make_docx, make_pdf

MB = 1024 * 1024


def check(path: Path, max_bytes: int = 25 * MB):
    return validate_source_file(path, max_bytes, 200 * MB)


def test_accepts_real_pdf_and_docx(tmp_path):
    assert check(make_pdf(tmp_path / "a.pdf", [["Hello"]])) == "pdf"
    assert check(make_docx(tmp_path / "a.docx", [("p", "Hello")])) == "docx"


def test_extension_is_case_insensitive(tmp_path):
    path = make_pdf(tmp_path / "A.PDF", [["Hello"]])
    assert check(path) == "pdf"


@pytest.mark.parametrize("name", ["notes.txt", "script.exe", "data.xlsx"])
def test_rejects_unsupported_extensions(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"content")
    with pytest.raises(FileValidationError, match="unsupported file type"):
        check(path)


def test_rejects_legacy_doc_with_guidance(tmp_path):
    path = tmp_path / "old.doc"
    path.write_bytes(b"\xd0\xcf\x11\xe0")
    with pytest.raises(FileValidationError, match="Save it as .docx"):
        check(path)


def test_rejects_renamed_file_posing_as_pdf(tmp_path):
    path = tmp_path / "fake.pdf"
    path.write_text("#!/bin/sh\nrm -rf /\n")
    with pytest.raises(FileValidationError, match="not a PDF"):
        check(path)


def test_rejects_zip_that_is_not_word(tmp_path):
    path = tmp_path / "fake.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("hello.txt", "hi")
    with pytest.raises(FileValidationError, match="not a Word document"):
        check(path)


def test_rejects_non_zip_docx(tmp_path):
    path = tmp_path / "fake.docx"
    path.write_text("plain text")
    with pytest.raises(FileValidationError, match="not a ZIP"):
        check(path)


def test_rejects_empty_missing_and_oversized(tmp_path):
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")
    with pytest.raises(FileValidationError, match="empty"):
        check(empty)
    with pytest.raises(FileValidationError, match="not found"):
        check(tmp_path / "missing.pdf")
    big = make_pdf(tmp_path / "big.pdf", [["x" * 50]] * 3)
    with pytest.raises(FileValidationError, match="exceeds"):
        check(big, max_bytes=100)


def test_rejects_docx_zip_bomb(tmp_path):
    path = make_docx(tmp_path / "a.docx", [("p", "Hello")])
    with pytest.raises(FileValidationError, match="ZIP bomb"):
        validate_source_file(path, 25 * MB, 10)


def test_ensure_within_blocks_escape(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    assert ensure_within(base, base / "file.pdf") == (base / "file.pdf").resolve()
    with pytest.raises(FileValidationError, match="escapes"):
        ensure_within(base, base / ".." / "outside.pdf")
