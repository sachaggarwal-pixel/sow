"""TXT, Markdown, EML and Outlook MSG inputs (Phase 2 formats)."""

from types import SimpleNamespace

import pytest

from sow_generator.knowledge.loaders import DocumentLoadError, extract_content
from sow_generator.knowledge.validation import PROJECT_INPUT_EXTENSIONS, FileValidationError, validate_source_file

from .conftest import make_docx, make_eml

MB = 1024 * 1024


def check(path):
    return validate_source_file(path, 25 * MB, 200 * MB, allowed=PROJECT_INPUT_EXTENSIONS)


def test_txt_paragraphs_numbered_headings_and_bullets(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("1 Scope\nThe portal covers invoices.\nIt excludes payroll.\n\n2 Actions\n- Send the data model\n",
                    encoding="utf-8")
    assert check(path) == "txt"
    blocks, _, _, warnings = extract_content(path, "txt", path.name)
    assert [(b.kind, b.text) for b in blocks] == [
        ("heading", "1 Scope"), ("paragraph", "The portal covers invoices. It excludes payroll."),
        ("heading", "2 Actions"), ("list_item", "- Send the data model")]
    assert blocks[1].section_path == ["1 Scope"]
    assert warnings == []


def test_txt_cp1252_fallback_is_flagged(tmp_path):
    path = tmp_path / "legacy.txt"
    path.write_bytes("Budget approved by caf\xe9 owner.".encode("cp1252"))
    blocks, _, _, warnings = extract_content(path, "txt", path.name)
    assert "café" in blocks[0].text
    assert warnings and "Windows-1252" in warnings[0]


def test_markdown_heading_levels(tmp_path):
    path = tmp_path / "desc.md"
    path.write_text("# Project Atlas\nIntro text.\n## Integrations\nSAP is the source of truth.\n", encoding="utf-8")
    blocks, title, _, _ = extract_content(path, "md", path.name)
    assert title == "Project Atlas"
    sap = next(b for b in blocks if b.text.startswith("SAP"))
    assert sap.section_path == ["Project Atlas", "Integrations"]


def test_binary_content_in_text_file_rejected(tmp_path):
    path = tmp_path / "evil.txt"
    path.write_bytes(b"MZ\x00\x00\x90binary")
    with pytest.raises(FileValidationError, match="binary"):
        check(path)


def test_eml_plain_text_with_headers(tmp_path):
    path = make_eml(tmp_path / "mail.eml", "Go-live date", "We need the portal live before the end of Q3.")
    assert check(path) == "eml"
    blocks, title, _, warnings = extract_content(path, "eml", path.name)
    assert blocks[0].kind == "heading" and blocks[0].text == "Email: Go-live date"
    assert "From: client.sponsor@example.test" in blocks[1].text
    body = next(b for b in blocks if "end of Q3" in b.text)
    assert body.section_path == ["Email: Go-live date"]
    assert title.startswith("Go-live date")
    assert warnings == []


def test_eml_html_only_body_is_converted(tmp_path):
    path = make_eml(tmp_path / "mail.eml", "HTML", "", html="<p>Invoices <b>must</b> be archived.</p><script>x()</script>")
    blocks, _, _, _ = extract_content(path, "eml", path.name)
    text = " ".join(b.text for b in blocks)
    assert "Invoices must be archived." in text
    assert "x()" not in text


def test_eml_attachments_are_flagged_not_read(tmp_path):
    path = make_eml(tmp_path / "mail.eml", "See attached", "Details attached.", attachment=("spec.pdf", b"%PDF-1.4"))
    _, _, _, warnings = extract_content(path, "eml", path.name)
    assert warnings == ["Attachments are not analysed; add them as separate inputs: spec.pdf"]


def test_eml_without_headers_rejected(tmp_path):
    path = tmp_path / "fake.eml"
    path.write_text("just some text, no headers at all\n")
    with pytest.raises(FileValidationError, match="no email headers"):
        check(path)


def test_msg_requires_ole_signature(tmp_path):
    path = tmp_path / "fake.msg"
    path.write_bytes(b"not an outlook file")
    with pytest.raises(FileValidationError, match="not an Outlook"):
        check(path)


def test_msg_loader_maps_fields(tmp_path, monkeypatch):
    import extract_msg

    closed = []
    fake = SimpleNamespace(subject="Kick-off notes", sender="pm@example.test", to="team@example.test", cc=None,
                           date="2026-12-01", body="Scope: invoice portal only.", htmlBody=None,
                           attachments=[SimpleNamespace(longFilename="plan.xlsx")],
                           close=lambda: closed.append(True))
    monkeypatch.setattr(extract_msg, "openMsg", lambda path: fake)
    path = tmp_path / "notes.msg"
    path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100)

    blocks, title, _, warnings = extract_content(path, "msg", path.name)
    assert blocks[0].text == "Email: Kick-off notes"
    assert any("invoice portal only" in b.text for b in blocks)
    assert "plan.xlsx" in warnings[0]
    assert closed == [True]


def test_unreadable_msg_raises_load_error(tmp_path, monkeypatch):
    import extract_msg

    def boom(path):
        raise OSError("corrupt")

    monkeypatch.setattr(extract_msg, "openMsg", boom)
    path = tmp_path / "bad.msg"
    path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    with pytest.raises(DocumentLoadError, match="unreadable Outlook message"):
        extract_content(path, "msg", path.name)


def test_knowledge_base_still_accepts_only_pdf_and_docx(tmp_path):
    path = tmp_path / "sop.txt"
    path.write_text("A rule.")
    with pytest.raises(FileValidationError, match="unsupported"):
        validate_source_file(path, 25 * MB, 200 * MB)
    assert validate_source_file(make_docx(tmp_path / "a.docx", [("p", "x")]), 25 * MB, 200 * MB) == "docx"
