"""Shared fixtures.

All documents built here are synthetic TEST FIXTURES. They are not organisational
policies and must never be ingested into a real knowledge base.
"""

import hashlib
import math
import re
from collections.abc import Callable
from pathlib import Path

import docx
import pytest
from fpdf import FPDF
from langchain_core.embeddings import Embeddings

from sow_generator.config import Settings
from sow_generator.knowledge.policy_extractor import ExtractionResult
from sow_generator.knowledge.service import KnowledgeBase

FIXTURE_NOTICE = "TEST FIXTURE - synthetic content, not an organisational policy."


class HashEmbeddings(Embeddings):
    """Deterministic bag-of-words embeddings: offline, fast, good enough for ranking tests."""

    dims = 512

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        for word in re.findall(r"[a-z0-9]{3,}", text.lower()):
            vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dims] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class FakePolicyLLM:
    """Returns scripted results and records every prompt it receives."""

    def __init__(self, respond: Callable[[str], ExtractionResult]):
        self._respond = respond
        self.calls: list[tuple[str, str]] = []

    def extract(self, system_prompt: str, user_prompt: str) -> ExtractionResult:
        self.calls.append((system_prompt, user_prompt))
        return self._respond(user_prompt)


# Opt-in switches that tests are allowed to read from the real environment.
_ALLOWED_ENV = {"SOW_RUN_MODEL_TESTS"}


@pytest.fixture(autouse=True)
def _isolate_sow_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests away from the developer's real configuration (data dir, model, limits)."""
    import os

    for name in list(os.environ):
        if name.upper().startswith("SOW_") and name.upper() not in _ALLOWED_ENV:
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return Settings(_env_file=None, data_dir=tmp_path / "data", chunk_size=400, chunk_overlap=50)


@pytest.fixture
def kb(settings: Settings) -> KnowledgeBase:
    return KnowledgeBase(settings, embeddings=HashEmbeddings())


def make_docx(path: Path, items: list[tuple[str, object]]) -> Path:
    """items: ("title"|"h1"|"h2"|"h3"|"p"|"list", text) or ("table", [[cells], ...])."""
    document = docx.Document()
    document.add_paragraph(FIXTURE_NOTICE)
    for kind, value in items:
        if kind == "title":
            document.add_heading(str(value), level=0)
        elif kind in ("h1", "h2", "h3"):
            document.add_heading(str(value), level=int(kind[1]))
        elif kind == "list":
            document.add_paragraph(str(value), style="List Bullet")
        elif kind == "table":
            rows = value  # type: ignore[assignment]
            table = document.add_table(rows=len(rows), cols=len(rows[0]))
            for r, row in enumerate(rows):
                for c, cell in enumerate(row):
                    table.cell(r, c).text = cell
        else:
            document.add_paragraph(str(value))
    document.save(str(path))
    return path


def make_pdf(
    path: Path,
    pages: list[list[str]],
    header: str | None = None,
    footer_page_numbers: bool = False,
    password: str | None = None,
) -> Path:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=False)
    if password:
        pdf.set_encryption(owner_password=password, user_password=password)
    for number, lines in enumerate(pages, start=1):
        pdf.add_page()
        pdf.set_font("Helvetica", size=11)
        if header:
            pdf.cell(0, 8, header, new_x="LMARGIN", new_y="NEXT")
        for line in lines:
            if line == "":
                pdf.ln(6)
            else:
                pdf.multi_cell(0, 6, line, new_x="LMARGIN", new_y="NEXT")
        if footer_page_numbers:
            pdf.set_y(-15)
            pdf.cell(0, 8, f"Page {number} of {len(pages)}")
    pdf.output(str(path))
    return path


SOP_DOCX_ITEMS: list[tuple[str, object]] = [
    ("title", "Fixture Delivery SOP"),
    ("h1", "1 Document Control"),
    ("p", "Every SOW must include a version history table and a document owner."),
    ("h1", "2 Approval"),
    ("p", "The delivery director shall approve every SOW before it is shared with a client."),
    ("list", "Commercial terms require finance sign-off."),
    ("h2", "2.1 Estimation"),
    ("p", "Estimates must use three-point estimation and include a contingency of at least 10 percent."),
    ("table", [["Field", "Rule"], ["Client name", "Mandatory"], ["Project code", "Mandatory"]]),
]


# ---- Phase 2 helpers ----

from email.message import EmailMessage  # noqa: E402

from sow_generator.projects.workspace import ProjectWorkspace  # noqa: E402
from sow_generator.requirements.models import Consolidation, SectionExtraction  # noqa: E402
from sow_generator.requirements.service import RequirementService  # noqa: E402


def empty_extraction(**items) -> SectionExtraction:
    base = dict(objectives=[], stakeholders=[], processes=[], requirements=[], assumptions=[],
                dependencies=[], ambiguities=[])
    base.update(items)
    return SectionExtraction(**base)


def empty_consolidation(**items) -> Consolidation:
    base = dict(duplicates=[], conflicts=[], inferred_requirements=[], proposed_requirements=[],
                inferred_assumptions=[], inferred_dependencies=[], gaps=[], questions=[])
    base.update(items)
    return Consolidation(**base)


class FakeStructuredLLM:
    """Dispatches on the requested schema; records (schema, system, user) for every call."""

    def __init__(self, extract=None, consolidate=None):
        self._extract = extract or (lambda user: empty_extraction())
        self._consolidate = consolidate or (lambda user: empty_consolidation())
        self.calls: list[tuple[type, str, str]] = []

    def invoke(self, schema, system_prompt, user_prompt):
        self.calls.append((schema, system_prompt, user_prompt))
        if schema is SectionExtraction:
            return self._extract(user_prompt)
        if schema is Consolidation:
            return self._consolidate(user_prompt)
        raise AssertionError(f"unexpected schema {schema}")

    def prompts(self, schema) -> list[str]:
        return [user for s, _, user in self.calls if s is schema]


def make_eml(path: Path, subject: str, body: str, *, html: str | None = None,
             attachment: tuple[str, bytes] | None = None) -> Path:
    msg = EmailMessage()
    msg["From"] = "client.sponsor@example.test"
    msg["To"] = "delivery@example.test"
    msg["Date"] = "Mon, 07 Dec 2026 10:00:00 +0000"
    msg["Subject"] = subject
    if html is not None and not body:
        msg.set_content(html, subtype="html")
    else:
        msg.set_content(body)
        if html is not None:
            msg.add_alternative(html, subtype="html")
    if attachment:
        msg.add_attachment(attachment[1], maintype="application", subtype="octet-stream", filename=attachment[0])
    path.write_bytes(msg.as_bytes())
    return path


@pytest.fixture
def workspace(settings: Settings) -> ProjectWorkspace:
    return ProjectWorkspace(settings)


@pytest.fixture
def service(settings: Settings, workspace: ProjectWorkspace) -> RequirementService:
    return RequirementService(settings, workspace)


BRD_ITEMS: list[tuple[str, object]] = [
    ("h1", "1 Objectives"),
    ("p", "The goal is to reduce invoice processing time for the finance team."),
    ("h1", "2 Requirements"),
    ("p", "Must have: suppliers can upload invoices as PDF files only."),
    ("p", "The portal should be fast and user-friendly."),
    ("p", "The finance manager approves each invoice before payment."),
]
