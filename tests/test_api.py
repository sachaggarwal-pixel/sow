"""HTTP API: login enforcement, uploads, and the Phase 1-2 flow with fakes."""

import base64

import pytest
from fastapi.testclient import TestClient

from sow_generator import cli
from sow_generator.api.app import create_app
from sow_generator.api.auth import hash_password, parse_basic, verify_password
from sow_generator.config import Settings
from sow_generator.knowledge.service import KnowledgeBase
from sow_generator.requirements.models import XAmbiguity

from .conftest import BRD_ITEMS, SOP_DOCX_ITEMS, FakeStructuredLLM, HashEmbeddings, empty_extraction, make_docx

PASSWORD = "correct horse battery"
HASH = hash_password(PASSWORD, iterations=1000)  # few iterations keep tests fast
AUTH = ("admin", PASSWORD)


def extract(user):
    if "fast and user-friendly" in user:
        return empty_extraction(ambiguities=[XAmbiguity(
            issue="Not measurable.", quote="The portal should be fast and user-friendly.",
            question="What does fast mean?")])
    return empty_extraction()


@pytest.fixture
def web_settings(tmp_path, monkeypatch) -> Settings:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return Settings(_env_file=None, data_dir=tmp_path / "data", chunk_size=400, chunk_overlap=50,
                    web_username="admin", web_password_hash=HASH, max_file_mb=1)


@pytest.fixture
def client(web_settings) -> TestClient:
    app = create_app(web_settings, kb=KnowledgeBase(web_settings, embeddings=HashEmbeddings()),
                     analysis_llm_factory=lambda s: FakeStructuredLLM(extract=extract))
    return TestClient(app)


def test_password_hash_roundtrip_and_rules():
    assert verify_password(PASSWORD, HASH)
    assert not verify_password("wrong password!!", HASH)
    assert not verify_password(PASSWORD, "garbage")
    with pytest.raises(ValueError):
        hash_password("short")
    assert parse_basic("Basic " + base64.b64encode(b"u:p:x").decode()) == ("u", "p:x")
    assert parse_basic("Bearer abc") is None


def test_refuses_to_start_without_login(tmp_path):
    with pytest.raises(RuntimeError, match="SOW_WEB_USERNAME"):
        create_app(Settings(_env_file=None, data_dir=tmp_path / "data"))


def test_every_route_but_health_needs_login(client):
    assert client.get("/health").json()["status"] == "ok"
    for path in ("/docs", "/openapi.json", "/api/projects", "/api/kb/documents"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.headers["www-authenticate"].startswith("Basic")
    assert client.get("/api/projects", auth=("admin", "wrong password!!")).status_code == 401
    assert client.get("/api/projects", auth=("root", PASSWORD)).status_code == 401
    assert client.get("/docs", auth=AUTH).status_code == 200


def test_knowledge_base_upload_search_review_and_checklist(client, tmp_path):
    sop = make_docx(tmp_path / "sop.docx", SOP_DOCX_ITEMS)
    with sop.open("rb") as f:
        r = client.post("/api/kb/documents", auth=AUTH, data={"doc_type": "sop"},
                        files={"file": ("../../etc/sop.docx", f)})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ingested"
    docs = client.get("/api/kb/documents", auth=AUTH).json()["documents"]
    assert [d["file_name"] for d in docs] == ["sop.docx"]  # path parts stripped

    hits = client.get("/api/kb/search", auth=AUTH, params={"q": "who approves the SOW"}).json()["passages"]
    assert "delivery director" in hits[0]["text"].lower()

    tmpl = make_docx(tmp_path / "template.docx", [("h1", "1 Scope of Work"), ("h1", "2 Sign-off")])
    with tmpl.open("rb") as f:
        client.post("/api/kb/documents", auth=AUTH, data={"doc_type": "sow_template"}, files={"file": ("t.docx", f)})
    policy_id = client.get("/api/kb/policies", auth=AUTH).json()["items"][0]["policy_id"]
    r = client.post(f"/api/kb/policies/{policy_id}/review", auth=AUTH, json={"status": "confirmed"})
    assert r.json()["reviewer"] == "admin"
    md = client.get("/api/kb/checklist", auth=AUTH, params={"format": "markdown"})
    assert md.text.startswith("# SOP Compliance Checklist")


def test_upload_validation(client, tmp_path, web_settings):
    bad = tmp_path / "notes.exe"
    bad.write_bytes(b"MZ")
    with bad.open("rb") as f:
        r = client.post("/api/kb/documents", auth=AUTH, data={"doc_type": "sop"}, files={"file": ("notes.exe", f)})
    assert r.status_code == 422
    big = tmp_path / "big.pdf"
    big.write_bytes(b"%PDF-" + b"0" * (2 * 1024 * 1024))
    with big.open("rb") as f:
        r = client.post("/api/kb/documents", auth=AUTH, data={"doc_type": "sop"}, files={"file": ("big.pdf", f)})
    assert r.status_code == 413
    r = client.post("/api/kb/documents", auth=AUTH, data={"doc_type": "not-a-type"},
                    files={"file": ("a.pdf", b"%PDF-")})
    assert r.status_code == 422
    # No upload leftovers.
    assert not any((web_settings.data_dir / "uploads").iterdir())


def test_project_analysis_flow(client, tmp_path):
    assert client.post("/api/projects", auth=AUTH, json={"project_id": "acme-portal", "name": "ACME"}).status_code == 201
    assert client.post("/api/projects", auth=AUTH, json={"project_id": "Bad_ID", "name": "x"}).status_code == 400
    brd = make_docx(tmp_path / "brd.docx", BRD_ITEMS)
    with brd.open("rb") as f:
        r = client.post("/api/projects/acme-portal/inputs", auth=AUTH,
                        data={"input_type": "brd", "provided_by": "PM"}, files={"file": ("brd.docx", f)})
    assert r.json()["input_id"] == "IN-001"
    r = client.post("/api/projects/acme-portal/inputs", auth=AUTH, data={"input_type": "clarification_answer"},
                    files={"file": ("a.md", b"# x")})
    assert r.status_code == 400

    assert client.get("/api/projects/acme-portal/analysis", auth=AUTH).status_code == 400  # none yet
    a = client.post("/api/projects/acme-portal/analysis", auth=AUTH).json()
    assert a["questions"][0]["id"] == "CLQ-001"
    md = client.get("/api/projects/acme-portal/analysis", auth=AUTH, params={"format": "markdown"}).text
    assert "CLQ-001" in md
    r = client.post("/api/projects/acme-portal/clarifications/CLQ-001/answer", auth=AUTH, json={"answer": "Under 2s."})
    assert r.json()["provided_by"] == "admin"
    assert len(client.get("/api/projects/acme-portal", auth=AUTH).json()["inputs"]) == 2
    assert client.get("/api/projects/missing-project", auth=AUTH).status_code == 400


def test_analysis_without_claude_key_is_503(web_settings):
    app = create_app(web_settings, kb=KnowledgeBase(web_settings, embeddings=HashEmbeddings()))
    c = TestClient(app)
    c.post("/api/projects", auth=AUTH, json={"project_id": "acme-portal", "name": "ACME"})
    r = c.post("/api/projects/acme-portal/analysis", auth=AUTH)
    assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"]
    assert c.get("/health").json()["claude_configured"] is False


def test_cli_hash_password(capsys):
    assert cli.main(["web", "hash-password", "--generate"]) == 0
    out = capsys.readouterr().out
    password = out.split("store it safely): ")[1].split("\n")[0]
    encoded = out.split("SOW_WEB_PASSWORD_HASH=")[1].strip()
    assert verify_password(password, encoded)
