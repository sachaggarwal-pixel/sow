import pytest

from sow_generator.knowledge.chunking import chunk_document
from sow_generator.knowledge.models import DocumentBlock, LoadedDocument


def make_doc(blocks):
    return LoadedDocument(document_id="doc-abc", file_name="f.pdf", file_type="pdf", doc_type="sop",
                          sha256="0" * 64, size_bytes=1, blocks=blocks)


def test_chunks_never_cross_section_or_page():
    doc = make_doc([
        DocumentBlock(kind="heading", text="1 Scope", level=1, page=1, section_path=["1 Scope"]),
        DocumentBlock(kind="paragraph", text="Scope text.", page=1, section_path=["1 Scope"]),
        DocumentBlock(kind="paragraph", text="More scope on page two.", page=2, section_path=["1 Scope"]),
        DocumentBlock(kind="heading", text="2 Approval", level=1, page=2, section_path=["2 Approval"]),
        DocumentBlock(kind="paragraph", text="Approval text.", page=2, section_path=["2 Approval"]),
    ])
    chunks = chunk_document(doc, chunk_size=300, chunk_overlap=20)

    assert [(c.page, c.section_path) for c in chunks] == [
        (1, ["1 Scope"]), (2, ["1 Scope"]), (2, ["2 Approval"])]
    assert chunks[0].text == "Section: 1 Scope\nScope text."
    assert [c.chunk_id for c in chunks] == ["doc-abc-00000", "doc-abc-00001", "doc-abc-00002"]


def test_long_sections_are_split_and_ids_are_deterministic():
    text = " ".join(f"Sentence number {n} about estimation." for n in range(80))
    doc = make_doc([DocumentBlock(kind="paragraph", text=text, page=1, section_path=["Est"])])
    first = chunk_document(doc, chunk_size=300, chunk_overlap=30)
    second = chunk_document(doc, chunk_size=300, chunk_overlap=30)
    assert len(first) > 1
    assert all(len(c.text) <= 300 + len("Section: Est\n") for c in first)
    assert [c.model_dump() for c in first] == [c.model_dump() for c in second]


def test_metadata_is_flat_and_omits_missing_page():
    doc = make_doc([DocumentBlock(kind="paragraph", text="Body.", section_path=["A", "B"])])
    meta = chunk_document(doc, 300, 20)[0].metadata()
    assert meta["section_path"] == "A > B"
    assert "page" not in meta
    assert all(isinstance(v, (str, int)) for v in meta.values())


def test_overlap_must_be_smaller_than_size():
    with pytest.raises(ValueError):
        chunk_document(make_doc([]), chunk_size=100, chunk_overlap=100)
