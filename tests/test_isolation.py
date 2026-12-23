"""Regression tests: tests stay out of real config, and a model switch fails safely."""

import os

import pytest

from sow_generator import cli
from sow_generator.knowledge import embeddings as embeddings_module
from sow_generator.knowledge.service import KnowledgeBase
from sow_generator.knowledge.vector_store import IndexMismatchError

from .conftest import SOP_DOCX_ITEMS, HashEmbeddings, make_docx


class SmallHashEmbeddings(HashEmbeddings):
    """Same as HashEmbeddings but 384-dimensional, standing in for a different model."""

    dims = 384


def test_real_sow_settings_are_hidden_from_tests():
    leaked = [n for n in os.environ if n.upper().startswith("SOW_") and n.upper() != "SOW_RUN_MODEL_TESTS"]
    assert leaked == []


def test_embedding_model_switch_is_refused_without_changes(settings, tmp_path):
    first = KnowledgeBase(settings, embeddings=HashEmbeddings())
    first.ingest_path(make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS), "sop")
    before = [r.document_id for r in first.registry.all()]
    raw_before = sorted(settings.raw_dir.iterdir())

    switched = KnowledgeBase(settings, embeddings=SmallHashEmbeddings())
    new_doc = make_docx(tmp_path / "other.docx", [("h1", "1 Other"), ("p", "A different procedure text.")])
    with pytest.raises(IndexMismatchError, match="512-dimensional.*gives 384"):
        switched.ingest_path(new_doc, "sop")
    with pytest.raises(IndexMismatchError):
        switched.index.search("approval")

    # Nothing changed: same registry, no stray raw copy, original index still searchable.
    reopened = KnowledgeBase(settings, embeddings=HashEmbeddings())
    assert [r.document_id for r in reopened.registry.all()] == before
    assert sorted(settings.raw_dir.iterdir()) == raw_before
    assert reopened.index.search("approve SOW", k=1)


def test_cli_reports_model_switch_clearly(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(embeddings_module, "build_embeddings", lambda settings: HashEmbeddings())
    path = make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS)
    assert cli.main(["kb", "ingest", str(path), "--type", "sop"]) == 0

    monkeypatch.setattr(embeddings_module, "build_embeddings", lambda settings: SmallHashEmbeddings())
    assert cli.main(["kb", "search", "approval"]) == 2
    out = capsys.readouterr().out
    assert "ERROR: The knowledge index" in out and "Traceback" not in out
