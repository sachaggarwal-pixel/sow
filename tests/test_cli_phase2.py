"""End-to-end CLI: project and analyze commands with a fake model."""

import json

import pytest

from sow_generator import cli
from sow_generator.requirements.models import XAmbiguity

from .conftest import BRD_ITEMS, FakeStructuredLLM, empty_extraction, make_docx


def extract(user):
    if "fast and user-friendly" in user:
        return empty_extraction(ambiguities=[XAmbiguity(
            issue="Not measurable.", quote="The portal should be fast and user-friendly.",
            question="What does fast mean?")])
    return empty_extraction()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def test_project_and_analysis_flow(tmp_path, monkeypatch, capsys):
    brd = make_docx(tmp_path / "brd.docx", BRD_ITEMS)
    assert cli.main(["project", "create", "acme-portal", "--name", "ACME Portal"]) == 0
    assert cli.main(["project", "add-input", "acme-portal", str(brd), "--type", "brd", "--provided-by", "PM"]) == 0
    assert "ADDED" in capsys.readouterr().out
    assert cli.main(["project", "show", "acme-portal"]) == 0
    assert "IN-001  brd" in capsys.readouterr().out

    monkeypatch.setattr(cli, "build_llm", lambda settings: FakeStructuredLLM(extract=extract))
    assert cli.main(["analyze", "run", "acme-portal"]) == 0
    out = capsys.readouterr().out
    assert "1 ambiguities" in out and "1 questions" in out

    assert cli.main(["analyze", "show", "acme-portal", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["questions"][0]["id"] == "CLQ-001"

    assert cli.main(["analyze", "answer", "acme-portal", "CLQ-001", "Under 2 seconds.", "--by", "PM"]) == 0
    assert "as input IN-002" in capsys.readouterr().out
    assert cli.main(["project", "list"]) == 0
    assert "2 inputs" in capsys.readouterr().out


def test_run_without_key_and_errors(capsys):
    assert cli.main(["project", "create", "acme-portal", "--name", "ACME"]) == 0
    assert cli.main(["analyze", "run", "acme-portal"]) == 2
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().out
    assert cli.main(["analyze", "show", "acme-portal"]) == 2
    assert "No analysis yet" in capsys.readouterr().out
    assert cli.main(["project", "create", "Bad_ID", "--name", "x"]) == 2
    assert cli.main(["project", "show", "missing-project"]) == 2


def test_cannot_upload_as_clarification_answer(tmp_path):
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    with pytest.raises(SystemExit):
        cli.main(["project", "add-input", "acme-portal", str(tmp_path / "a.md"), "--type", "clarification_answer"])
