"""End-to-end CLI runs against a temporary data directory with offline embeddings."""

import json

import pytest

from sow_generator import cli
from sow_generator.knowledge import embeddings as embeddings_module

from .conftest import SOP_DOCX_ITEMS, HashEmbeddings, make_docx


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # Settings() reads ./.env and writes ./data here
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(embeddings_module, "build_embeddings", lambda settings: HashEmbeddings())


def test_ingest_status_search_checklist(tmp_path, capsys):
    sop = make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS)
    assert cli.main(["kb", "ingest", str(sop), "--type", "sop"]) == 0
    assert "INGESTED" in capsys.readouterr().out

    assert cli.main(["kb", "status"]) == 0
    assert "sop.docx" in capsys.readouterr().out

    assert cli.main(["kb", "search", "who approves the SOW", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passages"][0]["source"]["file_name"] == "sop.docx"

    out_file = tmp_path / "out" / "checklist.md"
    assert cli.main(["kb", "checklist", "--output", str(out_file)]) == 0
    assert out_file.read_text(encoding="utf-8").startswith("# SOP Compliance Checklist")


def test_bad_file_gives_nonzero_exit(tmp_path, capsys):
    bad = tmp_path / "bad.pdf"
    bad.write_text("not a pdf")
    assert cli.main(["kb", "ingest", str(bad), "--type", "sop"]) == 1
    assert "FAILED" in capsys.readouterr().out


def test_extract_without_key_explains(capsys):
    assert cli.main(["kb", "extract-policy"]) == 2
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().out


def test_unknown_ids_give_usage_error(capsys):
    assert cli.main(["kb", "review", "APR-nope", "--status", "confirmed", "--reviewer", "t"]) == 2
    assert cli.main(["kb", "remove", "doc-nope"]) == 2
    assert "not found" in capsys.readouterr().out
