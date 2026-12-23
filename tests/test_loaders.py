import pytest

from sow_generator.knowledge.loaders import DocumentLoadError, load_document
from sow_generator.knowledge.normalize import normalize_for_match, normalize_text, remove_repeated_page_lines

from .conftest import SOP_DOCX_ITEMS, make_docx, make_pdf


def load(path, file_type):
    return load_document(path, file_type=file_type, document_id="doc-test", file_name=path.name,
                         doc_type="sop", sha256="0" * 64)


def test_docx_headings_sections_lists_and_tables(tmp_path):
    doc = load(make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS), "docx")

    assert doc.title == "Fixture Delivery SOP"
    headings = [(b.text, b.level) for b in doc.blocks if b.kind == "heading"]
    assert headings == [("1 Document Control", 1), ("2 Approval", 1), ("2.1 Estimation", 2)]

    approval = next(b for b in doc.blocks if b.text.startswith("The delivery director"))
    assert approval.section_path == ["2 Approval"]
    assert approval.page is None  # DOCX has no fixed pages

    bullet = next(b for b in doc.blocks if b.kind == "list_item")
    assert bullet.text == "Commercial terms require finance sign-off."

    table = next(b for b in doc.blocks if b.kind == "table")
    assert table.section_path == ["2 Approval", "2.1 Estimation"]
    assert "Client name | Mandatory" in table.text


def test_pdf_pages_numbered_headings_and_section_paths(tmp_path):
    path = make_pdf(tmp_path / "sop.pdf", [
        ["1 Scope", "The SOW must define what is out of scope.", "", "2 Approval"],
        ["2.1 Signatories", "The delivery director shall approve every SOW."],
    ])
    doc = load(path, "pdf")

    assert doc.page_count == 2
    headings = [(b.text, b.level, b.page) for b in doc.blocks if b.kind == "heading"]
    assert headings == [("1 Scope", 1, 1), ("2 Approval", 1, 1), ("2.1 Signatories", 2, 2)]
    rule = next(b for b in doc.blocks if "delivery director" in b.text)
    assert rule.page == 2
    assert rule.section_path == ["2 Approval", "2.1 Signatories"]


def test_numbered_sentence_is_not_a_heading(tmp_path):
    path = make_pdf(tmp_path / "sop.pdf", [["1. The SOW must be reviewed by legal before signature."]])
    doc = load(path, "pdf")
    assert not [b for b in doc.blocks if b.kind == "heading"]


def test_pdf_running_headers_and_page_numbers_removed(tmp_path):
    pages = [[f"Body text for page {n} about estimation rules."] for n in range(1, 5)]
    path = make_pdf(tmp_path / "sop.pdf", pages, header="ACME Internal - Confidential", footer_page_numbers=True)
    text = " ".join(b.text for b in load(path, "pdf").blocks)
    assert "ACME Internal" not in text
    assert "Page 1 of 4" not in text
    assert "Body text for page 3" in text


def test_encrypted_pdf_rejected(tmp_path):
    path = make_pdf(tmp_path / "locked.pdf", [["Secret"]], password="pw")
    with pytest.raises(DocumentLoadError, match="encrypted"):
        load(path, "pdf")


def test_pdf_without_text_is_flagged(tmp_path):
    path = make_pdf(tmp_path / "scan.pdf", [[], []])
    doc = load(path, "pdf")
    assert not doc.has_text
    assert any("no extractable text" in w for w in doc.warnings)


def test_corrupt_docx_raises_load_error(tmp_path):
    import zipfile

    path = tmp_path / "broken.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<bad")
        zf.writestr("word/document.xml", "<bad")
    with pytest.raises(DocumentLoadError, match="unreadable DOCX"):
        load(path, "docx")


def test_normalize_text_and_match_form():
    assert normalize_text("docu-\nment  is\u00a0“quoted”") == 'document is "quoted"'
    assert normalize_for_match("  The SOW\nMUST  be signed ") == "the sow must be signed"


def test_repeated_lines_need_enough_pages():
    two_pages = [["Header", "a"], ["Header", "b"]]
    assert remove_repeated_page_lines(two_pages) == two_pages
