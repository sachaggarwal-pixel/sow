"""Ingestion, indexing, retrieval, versioning and removal (offline embeddings)."""

import json

from sow_generator.knowledge.retrieval import NO_SOP_WARNING

from .conftest import SOP_DOCX_ITEMS, make_docx, make_pdf


def test_ingest_docx_and_search_with_source_reference(kb, tmp_path):
    path = make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS)
    [result] = kb.ingest_path(path, "sop")

    assert result.status == "ingested"
    assert result.chunk_count > 0
    hits = kb.index.search("who must approve the SOW delivery director", k=3)
    assert hits[0].source.file_name == "sop.docx"
    assert hits[0].source.section_path == ["2 Approval"]
    assert "delivery director" in hits[0].text


def test_ingest_pdf_keeps_page_numbers(kb, tmp_path):
    path = make_pdf(tmp_path / "est.pdf", [
        ["1 Overview", "General overview of delivery."],
        ["2 Estimation", "Contingency must be added to every estimate."],
    ])
    kb.ingest_path(path, "estimation_methodology")
    hit = kb.index.search("contingency estimate", k=1)[0]
    assert hit.source.page == 2
    assert hit.source.doc_type == "estimation_methodology"


def test_reingesting_same_file_is_idempotent(kb, tmp_path):
    path = make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS)
    first = kb.ingest_path(path, "sop")[0]
    count = kb.index.count()
    second = kb.ingest_path(path, "sop")[0]
    assert second.status == "unchanged"
    assert second.document_id == first.document_id
    assert kb.index.count() == count


def test_same_content_with_different_type_is_refused(kb, tmp_path):
    path = make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS)
    kb.ingest_path(path, "sop")
    result = kb.ingest_path(path, "guideline")[0]
    assert result.status == "failed"
    assert "already ingested as 'sop'" in result.error


def test_new_version_replaces_old_version(kb, tmp_path):
    path = tmp_path / "sop.docx"
    make_docx(path, [("h1", "Approval"), ("p", "Old rule: the account manager approves.")])
    old = kb.ingest_path(path, "sop")[0]
    make_docx(path, [("h1", "Approval"), ("p", "New rule: the delivery director approves.")])
    new = kb.ingest_path(path, "sop")[0]

    assert new.superseded == [old.document_id]
    assert kb.registry.get(old.document_id) is None
    assert kb.index.count(old.document_id) == 0
    texts = " ".join(h.text for h in kb.index.search("approves", k=5))
    assert "Old rule" not in texts and "New rule" in texts


def test_folder_ingest_reports_each_file_and_failures(kb, tmp_path):
    folder = tmp_path / "docs"
    folder.mkdir()
    make_docx(folder / "a.docx", [("p", "Rule A about scope.")])
    make_pdf(folder / "b.pdf", [["Rule B about scope."]])
    (folder / "fake.pdf").write_text("not a pdf")
    (folder / "ignored.txt").write_text("ignored")

    results = {r.file_name: r for r in kb.ingest_path(folder, "sop")}
    assert results["a.docx"].status == "ingested"
    assert results["b.pdf"].status == "ingested"
    assert results["fake.pdf"].status == "failed"
    assert "ignored.txt" not in results


def test_scanned_pdf_is_rejected_and_not_stored(kb, tmp_path, settings):
    result = kb.ingest_path(make_pdf(tmp_path / "scan.pdf", [[]]), "sop")[0]
    assert result.status == "failed"
    assert "no extractable text" in result.error
    assert list(settings.raw_dir.iterdir()) == []


def test_original_is_copied_into_isolated_store(kb, tmp_path, settings):
    path = make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS)
    result = kb.ingest_path(path, "sop")[0]
    stored = settings.raw_dir / f"{result.document_id}.docx"
    assert stored.read_bytes() == path.read_bytes()


def test_template_ingest_creates_section_items_without_llm(kb, tmp_path):
    path = make_docx(tmp_path / "template.docx", [
        ("h1", "1 Executive Summary"), ("p", "<summary>"),
        ("h1", "2 Scope of Work"), ("h2", "2.1 Out of Scope"),
    ])
    result = kb.ingest_path(path, "sow_template")[0]
    assert result.template_sections == 3
    items = kb.policies.items(categories=["sow_section"])
    assert [i.title for i in items] == ["1 Executive Summary", "2 Scope of Work", "2.1 Out of Scope"]
    assert all(i.obligation == "unspecified" and i.review_status == "pending_confirmation" for i in items)
    assert items[2].source.section_path == ["2 Scope of Work", "2.1 Out of Scope"]
    assert kb.settings.policy_path.exists()


def test_remove_deletes_everything_derived(kb, tmp_path, settings):
    result = kb.ingest_path(make_docx(tmp_path / "t.docx", [("h1", "Scope"), ("p", "x y z")]), "sow_template")[0]
    kb.remove(result.document_id)
    assert kb.registry.all() == []
    assert kb.index.count() == 0
    assert kb.policies.policy.items == []
    assert list(settings.raw_dir.iterdir()) == []


def test_retrieval_warns_when_no_sop_ingested(kb, tmp_path):
    kb.ingest_path(make_docx(tmp_path / "old.docx", [("p", "A past SOW for a CRM project.")]), "historical_sow")
    ctx = kb.retriever.retrieve("CRM project")
    assert NO_SOP_WARNING in ctx.warnings
    assert kb.retriever.examples("CRM")[0].source.doc_type == "historical_sow"


def test_policy_keyword_match_ignores_stopwords_and_boilerplate(kb, tmp_path):
    kb.ingest_path(make_docx(tmp_path / "t.docx", [
        ("h1", "1 Executive Summary"), ("h1", "3 Approval and Sign-off")]), "sow_template")
    ctx = kb.retriever.retrieve("who signs off the statement of work section")
    assert [p.title for p in ctx.policies] == ["3 Approval and Sign-off"]


def test_retrieval_filters_by_document_type(kb, tmp_path):
    kb.ingest_path(make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS), "sop")
    kb.ingest_path(make_docx(tmp_path / "old.docx", [("p", "Approval was given by the director.")]), "historical_sow")
    ctx = kb.retriever.retrieve("approval director", doc_types=["historical_sow"])
    assert ctx.passages and {h.source.doc_type for h in ctx.passages} == {"historical_sow"}


def test_audit_log_records_ingestion_and_rejection(kb, tmp_path, settings):
    kb.ingest_path(make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS), "sop")
    (tmp_path / "bad.pdf").write_text("nope")
    kb.ingest_path(tmp_path / "bad.pdf", "sop")
    events = [json.loads(line)["event"] for line in settings.audit_log_path.read_text().splitlines()]
    assert events == ["document_ingested", "document_rejected"]
    assert "delivery director" not in settings.audit_log_path.read_text()  # no document content in the audit log
