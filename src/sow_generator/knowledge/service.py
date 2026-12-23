"""KnowledgeBase: one entry point for ingestion, policy extraction, review and retrieval.

The CLI uses it now; a FastAPI layer can use the same class later.
"""

import hashlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from langchain_core.embeddings import Embeddings

from ..config import Settings
from ..logging_config import AuditLog
from . import embeddings as embeddings_module
from .checklist import build_checklist
from .chunking import chunk_document
from .loaders import DocumentLoadError, load_document
from .models import ComplianceChecklist, DocumentRecord, DocumentType, LoadedDocument, ReviewStatus, SourceDocumentRef
from .policy_extractor import ExtractionReport, PolicyExtractor, PolicyLLM, template_section_items
from .retrieval import KnowledgeRetriever
from .storage import DocumentRegistry, PolicyStore
from .validation import ALLOWED_EXTENSIONS, FileValidationError, ensure_within, validate_source_file
from .vector_store import KnowledgeIndex

logger = logging.getLogger(__name__)


@dataclass
class IngestResult:
    file_name: str
    status: Literal["ingested", "unchanged", "failed"]
    document_id: str | None = None
    doc_type: str | None = None
    chunk_count: int = 0
    template_sections: int = 0
    superseded: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


class KnowledgeBase:
    def __init__(self, settings: Settings, embeddings: Embeddings | None = None):
        settings.ensure_dirs()
        self.settings = settings
        self.registry = DocumentRegistry(settings.registry_path)
        self.policies = PolicyStore(settings.policy_path)
        self.audit = AuditLog(settings.audit_log_path)
        self._embeddings = embeddings
        self._index: KnowledgeIndex | None = None

    @property
    def index(self) -> KnowledgeIndex:
        # Created lazily so commands that don't need embeddings never load the model.
        if self._index is None:
            emb = self._embeddings or embeddings_module.build_embeddings(self.settings)
            self._index = KnowledgeIndex(self.settings.chroma_dir, emb, self.settings.collection_name)
        return self._index

    @property
    def retriever(self) -> KnowledgeRetriever:
        return KnowledgeRetriever(self.index, self.policies, self.registry)

    # ---- Ingestion ----

    def ingest_path(self, path: Path, doc_type: DocumentType) -> list[IngestResult]:
        """Ingest one file, or every .pdf/.docx under a folder."""
        if path.is_dir():
            files = sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in ALLOWED_EXTENSIONS)
            if not files:
                return [IngestResult(file_name=str(path), status="failed", error="No .pdf or .docx files found")]
            return [self.ingest_file(f, doc_type) for f in files]
        return [self.ingest_file(path, doc_type)]

    def ingest_file(self, path: Path, doc_type: DocumentType) -> IngestResult:
        try:
            return self._ingest(path, doc_type)
        except (FileValidationError, DocumentLoadError) as exc:
            self.audit.record("document_rejected", file_name=path.name, doc_type=doc_type, reason=str(exc))
            return IngestResult(file_name=path.name, status="failed", doc_type=doc_type, error=str(exc))

    def _ingest(self, path: Path, doc_type: DocumentType) -> IngestResult:
        s = self.settings
        file_type = validate_source_file(path, s.max_file_bytes, s.max_docx_uncompressed_mb * 1024 * 1024)
        data = path.read_bytes()
        sha256 = hashlib.sha256(data).hexdigest()
        document_id = f"doc-{sha256[:16]}"

        existing = self.registry.get(document_id)
        if existing is not None:
            if existing.doc_type != doc_type:
                raise FileValidationError(
                    f"{path.name}: identical content is already ingested as '{existing.doc_type}' "
                    f"({document_id}). Remove it first to re-classify."
                )
            return IngestResult(file_name=path.name, status="unchanged", document_id=document_id,
                                doc_type=doc_type, chunk_count=existing.chunk_count)

        # Work on an isolated copy inside the data directory, never on the user's original.
        stored = ensure_within(s.raw_dir, s.raw_dir / f"{document_id}.{file_type}")
        stored.write_bytes(data)
        try:
            doc = load_document(stored, file_type=file_type, document_id=document_id,
                                file_name=path.name, doc_type=doc_type, sha256=sha256)
            if not doc.has_text:
                raise DocumentLoadError(f"{path.name}: no extractable text (scanned document? OCR is not supported)")
            chunks = chunk_document(doc, s.chunk_size, s.chunk_overlap)
        except Exception:
            stored.unlink(missing_ok=True)
            raise

        # Check before removing superseded versions, so a mismatch leaves the knowledge base untouched.
        try:
            self.index.ensure_compatible()
        except Exception:
            stored.unlink(missing_ok=True)
            raise

        # A new version of the same file name and type replaces the old one.
        superseded = [r.document_id for r in self.registry.find_by_name(path.name, doc_type)]
        for old_id in superseded:
            self._remove(old_id)

        self.index.upsert(chunks)
        template_count = 0
        if doc_type == "sow_template":
            items = template_section_items(doc)
            template_count = len(items)
            self.policies.replace_document_items(self._ref(doc), items, [], "template_structure")
        self.registry.add(DocumentRecord(
            document_id=document_id, file_name=path.name, file_type=file_type, doc_type=doc_type,
            sha256=sha256, size_bytes=len(data), page_count=doc.page_count, chunk_count=len(chunks),
            stored_path=str(stored), warnings=doc.warnings,
        ))
        self.registry.save()
        self.policies.save()
        self.audit.record("document_ingested", document_id=document_id, file_name=path.name, doc_type=doc_type,
                          sha256=sha256, chunks=len(chunks), superseded=superseded)
        logger.info("document ingested", extra={"document_id": document_id, "doc_type": doc_type, "chunks": len(chunks)})
        return IngestResult(file_name=path.name, status="ingested", document_id=document_id, doc_type=doc_type,
                            chunk_count=len(chunks), template_sections=template_count,
                            superseded=superseded, warnings=doc.warnings)

    @staticmethod
    def _ref(doc: LoadedDocument) -> SourceDocumentRef:
        return SourceDocumentRef(document_id=doc.document_id, file_name=doc.file_name,
                                 doc_type=doc.doc_type, sha256=doc.sha256)

    def _remove(self, document_id: str) -> DocumentRecord | None:
        record = self.registry.remove(document_id)
        if record is None:
            return None
        self.index.delete_document(document_id)
        self.policies.remove_document(document_id)
        stored = Path(record.stored_path)
        if stored.exists():
            ensure_within(self.settings.raw_dir, stored).unlink()
        return record

    def remove(self, document_id: str) -> DocumentRecord:
        record = self._remove(document_id)
        if record is None:
            raise KeyError(document_id)
        self.registry.save()
        self.policies.save()
        self.audit.record("document_removed", document_id=document_id, file_name=record.file_name)
        return record

    def load(self, document_id: str) -> LoadedDocument:
        record = self.registry.get(document_id)
        if record is None:
            raise KeyError(document_id)
        stored = ensure_within(self.settings.raw_dir, Path(record.stored_path))
        return load_document(stored, file_type=record.file_type, document_id=record.document_id,
                             file_name=record.file_name, doc_type=record.doc_type, sha256=record.sha256)

    # ---- Policy extraction and review ----

    def extract_policies(self, llm: PolicyLLM, document_ids: list[str] | None = None) -> list[ExtractionReport]:
        """Run grounded LLM extraction. Defaults to all SOP-like documents (not historical SOWs)."""
        policy_types = {"sop", "guideline", "estimation_methodology", "governance", "sow_template"}
        records = [r for r in self.registry.all()
                   if (document_ids and r.document_id in document_ids)
                   or (not document_ids and r.doc_type in policy_types)]
        if document_ids:
            missing = set(document_ids) - {r.document_id for r in records}
            if missing:
                raise KeyError(", ".join(sorted(missing)))
        extractor = PolicyExtractor(llm, self.settings.extraction_section_chars)
        reports = []
        for record in records:
            doc = self.load(record.document_id)
            report = extractor.extract(doc)
            self.policies.replace_document_items(self._ref(doc), report.accepted, report.rejected, "llm_extraction")
            self.policies.save()
            self.audit.record("policies_extracted", document_id=record.document_id, model=self.settings.llm_model,
                              accepted=len(report.accepted), rejected=len(report.rejected),
                              failed_sections=len(report.failed_sections))
            reports.append(report)
        return reports

    def review_policy(self, policy_id: str, status: ReviewStatus, reviewer: str) -> None:
        item = self.policies.set_review_status(policy_id, status)
        self.policies.save()
        self.audit.record("policy_reviewed", policy_id=policy_id, status=status, reviewer=reviewer,
                          document_id=item.source.document_id)

    def checklist(self) -> ComplianceChecklist:
        return build_checklist(self.policies.policy, self.registry)
