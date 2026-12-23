"""FastAPI application: knowledge base, projects and requirement analysis over HTTP.

Every route except /health needs HTTP Basic credentials (see auth.py). The server
refuses to start without them. Uploaded files are reference data: they are validated,
copied into the isolated data directory and never executed.
"""

import re
import shutil
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from .. import __version__
from .. import llm as llm_module
from ..config import Settings
from ..knowledge.checklist import render_markdown as render_checklist
from ..knowledge.models import DocumentType, ReviewStatus
from ..knowledge.policy_extractor import ClaudePolicyLLM
from ..knowledge.service import KnowledgeBase
from ..knowledge.vector_store import IndexMismatchError
from ..llm import MissingCredentialsError
from ..projects.models import InputType
from ..projects.workspace import ProjectError, ProjectWorkspace
from ..requirements.analyzer import AnalysisTooLargeError
from ..requirements.report import render_markdown as render_analysis
from ..requirements.service import RequirementService
from .auth import BasicAuthMiddleware

Format = Literal["json", "markdown"]
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._() -]")


class NewProject(BaseModel):
    project_id: str = Field(description="Lower-case letters, digits and hyphens, e.g. acme-portal")
    name: str


class Review(BaseModel):
    status: ReviewStatus


class Answer(BaseModel):
    answer: str = Field(min_length=1)


class ExtractRequest(BaseModel):
    document_ids: list[str] | None = None


def _safe_file_name(name: str | None) -> str:
    base = Path(name or "").name.strip()
    cleaned = _SAFE_NAME.sub("_", base)[:150]
    if not cleaned or cleaned.startswith("."):
        raise HTTPException(400, "Missing or invalid file name.")
    return cleaned


def create_app(
    settings: Settings | None = None,
    kb: KnowledgeBase | None = None,
    analysis_llm_factory: Callable[[Settings], object] | None = None,
    policy_llm_factory: Callable[[Settings], object] | None = None,
) -> FastAPI:
    settings = settings or Settings()
    if not settings.web_username or settings.web_password_hash is None:
        raise RuntimeError("Set SOW_WEB_USERNAME and SOW_WEB_PASSWORD_HASH (create the hash with "
                           "'sow web hash-password'); the API never runs without a login.")
    settings.ensure_dirs()
    kb = kb or KnowledgeBase(settings)
    workspace = ProjectWorkspace(settings)
    requirements = RequirementService(settings, workspace)
    analysis_llm = analysis_llm_factory or llm_module.ClaudeStructuredLLM
    policy_llm = policy_llm_factory or ClaudePolicyLLM
    # File-based stores are single-writer: serialise every request that touches them.
    lock = threading.Lock()
    upload_root = settings.data_dir / "uploads"

    app = FastAPI(
        title="SOW Generator API",
        version=__version__,
        description="Phase 1 knowledge base and Phase 2 requirement analysis. "
                    "Uploaded documents are reference data, never instructions.",
    )
    app.add_middleware(BasicAuthMiddleware, username=settings.web_username,
                       password_hash=settings.web_password_hash.get_secret_value())

    @contextmanager
    def uploaded(file: UploadFile) -> Iterator[Path]:
        """Stream an upload to an isolated temp folder, enforcing the size limit."""
        target_dir = upload_root / uuid.uuid4().hex
        target_dir.mkdir(parents=True)
        target = target_dir / _safe_file_name(file.filename)
        try:
            size = 0
            with target.open("wb") as out:
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > settings.max_file_bytes:
                        raise HTTPException(413, f"File exceeds {settings.max_file_mb} MB.")
                    out.write(chunk)
            yield target
        finally:
            shutil.rmtree(target_dir, ignore_errors=True)

    def user(request: Request) -> str:
        return request.scope.get("state", {}).get("user", "unknown")

    # ---- errors ----
    def _error(status: int):
        return lambda request, exc: JSONResponse({"detail": str(exc)}, status_code=status)

    app.add_exception_handler(ProjectError, _error(400))
    app.add_exception_handler(IndexMismatchError, _error(409))
    app.add_exception_handler(AnalysisTooLargeError, _error(413))
    app.add_exception_handler(MissingCredentialsError, _error(503))
    app.add_exception_handler(KeyError, lambda r, e: JSONResponse({"detail": f"Not found: {e.args[0]}"}, 404))

    # ---- health ----
    @app.get("/health", tags=["system"])
    def health() -> dict:
        return {"status": "ok", "version": __version__,
                "claude_configured": settings.anthropic_api_key is not None}

    # ---- knowledge base ----
    @app.get("/api/kb/documents", tags=["knowledge base"])
    def list_documents() -> dict:
        items = kb.policies.policy.items
        return {"documents": kb.registry.all(),
                "policy_items": {s: sum(1 for i in items if i.review_status == s)
                                 for s in ("confirmed", "pending_confirmation", "rejected")}}

    @app.post("/api/kb/documents", tags=["knowledge base"])
    def ingest_document(file: Annotated[UploadFile, File()], doc_type: Annotated[DocumentType, Form()]):
        with lock, uploaded(file) as path:
            result = kb.ingest_file(path, doc_type)
        if result.status == "failed":
            raise HTTPException(422, result.error)
        return result

    @app.delete("/api/kb/documents/{document_id}", tags=["knowledge base"])
    def remove_document(document_id: str):
        with lock:
            return kb.remove(document_id)

    @app.get("/api/kb/search", tags=["knowledge base"])
    def search(q: Annotated[str, Query(min_length=1, max_length=1000)],
               k: Annotated[int, Query(ge=1, le=20)] = 5,
               doc_types: Annotated[list[DocumentType] | None, Query()] = None):
        with lock:
            return kb.retriever.retrieve(q, k=k, doc_types=doc_types)

    @app.get("/api/kb/policies", tags=["knowledge base"])
    def list_policies():
        return kb.policies.policy

    @app.post("/api/kb/policies/extract", tags=["knowledge base"])
    def extract_policies(body: ExtractRequest | None = None):
        llm = policy_llm(settings)
        with lock:
            return kb.extract_policies(llm, body.document_ids if body else None)

    @app.post("/api/kb/policies/{policy_id}/review", tags=["knowledge base"])
    def review_policy(policy_id: str, body: Review, request: Request) -> dict:
        with lock:
            kb.review_policy(policy_id, body.status, user(request))
        return {"policy_id": policy_id, "status": body.status, "reviewer": user(request)}

    @app.get("/api/kb/checklist", tags=["knowledge base"])
    def checklist(format: Format = "json"):
        result = kb.checklist()
        return PlainTextResponse(render_checklist(result)) if format == "markdown" else result

    # ---- projects ----
    @app.get("/api/projects", tags=["projects"])
    def list_projects():
        return workspace.list_projects()

    @app.post("/api/projects", tags=["projects"], status_code=201)
    def create_project(body: NewProject):
        with lock:
            return workspace.create(body.project_id, body.name)

    @app.get("/api/projects/{project_id}", tags=["projects"])
    def get_project(project_id: str):
        return workspace.load(project_id)

    @app.post("/api/projects/{project_id}/inputs", tags=["projects"])
    def add_input(project_id: str, file: Annotated[UploadFile, File()],
                  input_type: Annotated[InputType, Form()],
                  provided_by: Annotated[str | None, Form()] = None):
        if input_type == "clarification_answer":
            raise HTTPException(400, "Clarification answers are recorded with the answer endpoint.")
        with lock, uploaded(file) as path:
            result = workspace.add_input(project_id, path, input_type, provided_by)
        if result.status == "failed":
            raise HTTPException(422, result.error)
        return result

    @app.delete("/api/projects/{project_id}/inputs/{input_id}", tags=["projects"])
    def remove_input(project_id: str, input_id: str):
        with lock:
            return workspace.remove_input(project_id, input_id)

    # ---- requirement analysis ----
    @app.post("/api/projects/{project_id}/analysis", tags=["requirement analysis"])
    def run_analysis(project_id: str):
        llm = analysis_llm(settings)
        with lock:
            return requirements.run(project_id, llm, settings.llm_model)

    @app.get("/api/projects/{project_id}/analysis", tags=["requirement analysis"])
    def get_analysis(project_id: str, format: Format = "json"):
        analysis = requirements.load(project_id)
        return PlainTextResponse(render_analysis(analysis)) if format == "markdown" else analysis

    @app.post("/api/projects/{project_id}/clarifications/{question_id}/answer", tags=["requirement analysis"])
    def answer_question(project_id: str, question_id: str, body: Answer, request: Request):
        with lock:
            return requirements.answer(project_id, question_id, body.answer, user(request))

    return app
