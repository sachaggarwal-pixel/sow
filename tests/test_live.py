"""Tests against real services. They skip (with a reason) when the prerequisite is missing."""

import os

import pytest

from sow_generator.config import Settings
from sow_generator.knowledge.policy_extractor import ClaudePolicyLLM
from sow_generator.knowledge.service import KnowledgeBase

from .conftest import SOP_DOCX_ITEMS, make_docx


@pytest.mark.local_model
@pytest.mark.skipif(os.environ.get("SOW_RUN_MODEL_TESTS") != "1",
                    reason="set SOW_RUN_MODEL_TESTS=1 to download and run the local ONNX embedding model (~80 MB)")
def test_local_onnx_embeddings_rank_relevant_chunk_first(tmp_path):
    kb = KnowledgeBase(Settings(_env_file=None, data_dir=tmp_path / "data"))
    kb.ingest_path(make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS), "sop")
    hit = kb.index.search("Who has to sign off the statement of work?", k=1)[0]
    assert hit.source.section_path == ["2 Approval"]


@pytest.mark.live_llm
@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY is not set")
def test_claude_extracts_grounded_policies(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    kb = KnowledgeBase(settings)
    kb.ingest_path(make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS), "sop")
    [report] = kb.extract_policies(ClaudePolicyLLM(settings))

    assert not report.failed_sections
    categories = {i.category for i in report.accepted}
    assert "approval_rule" in categories
    assert all(i.source_quote for i in report.accepted)


@pytest.mark.live_llm
@pytest.mark.skipif(not os.environ.get("ANTHROPIC_API_KEY"), reason="ANTHROPIC_API_KEY is not set")
def test_claude_requirement_analysis_end_to_end(tmp_path):
    from sow_generator.llm import ClaudeStructuredLLM
    from sow_generator.projects.workspace import ProjectWorkspace
    from sow_generator.requirements.service import RequirementService

    from .conftest import BRD_ITEMS

    settings = Settings(data_dir=tmp_path / "data")
    workspace = ProjectWorkspace(settings)
    workspace.create("live-test", "Live test")
    workspace.add_input("live-test", make_docx(tmp_path / "brd.docx", BRD_ITEMS), "brd")
    analysis = RequirementService(settings, workspace).run("live-test", ClaudeStructuredLLM(settings),
                                                           settings.llm_model)

    assert not analysis.failed_sections
    explicit = [r for r in analysis.requirements if r.classification == "explicit"]
    assert explicit and all(r.evidence for r in explicit)
    assert analysis.ambiguities  # "fast and user-friendly"
    assert analysis.questions
