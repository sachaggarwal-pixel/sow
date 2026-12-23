"""Pydantic models for the SOP knowledge base.

Every policy item carries a verbatim quote and a source location, so nothing
in the knowledge base can exist without a traceable origin.
"""

import hashlib
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

DocumentType = Literal[
    "sop",
    "sow_template",
    "historical_sow",
    "guideline",
    "estimation_methodology",
    "governance",
]
DOCUMENT_TYPES: tuple[str, ...] = DocumentType.__args__  # type: ignore[attr-defined]

FileType = Literal["pdf", "docx", "txt", "md", "eml", "msg"]
BlockKind = Literal["heading", "paragraph", "list_item", "table"]

PolicyCategory = Literal[
    "sow_section",
    "required_field",
    "approval_rule",
    "document_policy",
    "estimation_policy",
    "governance_rule",
]
POLICY_CATEGORIES: tuple[str, ...] = PolicyCategory.__args__  # type: ignore[attr-defined]

Obligation = Literal["mandatory", "recommended", "informational", "unspecified"]
ReviewStatus = Literal["pending_confirmation", "confirmed", "rejected"]
ExtractionMethod = Literal["template_structure", "llm_extraction"]


def utc_now() -> datetime:
    return datetime.now(UTC)


class SourceLocation(BaseModel):
    """Where a piece of knowledge came from."""

    document_id: str
    file_name: str
    doc_type: DocumentType
    page: int | None = None
    section_path: list[str] = Field(default_factory=list)

    def label(self) -> str:
        parts = [self.file_name]
        if self.page is not None:
            parts.append(f"p. {self.page}")
        if self.section_path:
            parts.append("section " + " > ".join(self.section_path))
        return ", ".join(parts)


class DocumentBlock(BaseModel):
    """One heading, paragraph, list item or table from a loaded document."""

    kind: BlockKind
    text: str
    level: int | None = None  # heading level, 1 = top
    page: int | None = None  # 1-based; None for DOCX (no fixed pagination)
    section_path: list[str] = Field(default_factory=list)


class LoadedDocument(BaseModel):
    document_id: str
    file_name: str
    file_type: FileType
    doc_type: DocumentType
    sha256: str
    size_bytes: int
    title: str | None = None
    page_count: int | None = None
    blocks: list[DocumentBlock]
    warnings: list[str] = Field(default_factory=list)

    @property
    def has_text(self) -> bool:
        return any(block.text.strip() for block in self.blocks)


class Chunk(BaseModel):
    chunk_id: str
    document_id: str
    file_name: str
    doc_type: DocumentType
    chunk_index: int
    text: str
    page: int | None = None
    section_path: list[str] = Field(default_factory=list)

    def metadata(self) -> dict[str, str | int]:
        """Flat metadata for the vector store (Chroma rejects None and lists)."""
        data: dict[str, str | int] = {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "file_name": self.file_name,
            "doc_type": self.doc_type,
            "chunk_index": self.chunk_index,
            "section_path": " > ".join(self.section_path),
        }
        if self.page is not None:
            data["page"] = self.page
        return data


class DocumentRecord(BaseModel):
    """Registry entry for an ingested document."""

    document_id: str
    file_name: str
    file_type: FileType
    doc_type: DocumentType
    sha256: str
    size_bytes: int
    page_count: int | None = None
    chunk_count: int
    stored_path: str
    ingested_at: datetime = Field(default_factory=utc_now)
    warnings: list[str] = Field(default_factory=list)


class PolicyItem(BaseModel):
    """A single organisational rule, grounded in a verbatim source quote."""

    policy_id: str
    category: PolicyCategory
    title: str
    requirement: str
    obligation: Obligation
    source_quote: str
    source: SourceLocation
    extraction_method: ExtractionMethod
    review_status: ReviewStatus = "pending_confirmation"
    extracted_at: datetime = Field(default_factory=utc_now)

    @staticmethod
    def make_id(category: str, document_id: str, quote: str) -> str:
        prefix = {
            "sow_section": "SEC",
            "required_field": "FLD",
            "approval_rule": "APR",
            "document_policy": "DOC",
            "estimation_policy": "EST",
            "governance_rule": "GOV",
        }[category]
        digest = hashlib.sha256(f"{category}|{document_id}|{quote}".encode()).hexdigest()[:10]
        return f"{prefix}-{digest}"


class RejectedExtraction(BaseModel):
    """A model-proposed item that failed grounding checks. Kept for review, never used."""

    document_id: str
    file_name: str
    category: str
    title: str
    source_quote: str
    reason: str


class SourceDocumentRef(BaseModel):
    document_id: str
    file_name: str
    doc_type: DocumentType
    sha256: str


class SOPPolicy(BaseModel):
    """The structured SOP policy file (sop_policy.json)."""

    schema_version: Literal["1.0"] = "1.0"
    updated_at: datetime = Field(default_factory=utc_now)
    source_documents: list[SourceDocumentRef] = Field(default_factory=list)
    items: list[PolicyItem] = Field(default_factory=list)
    rejected: list[RejectedExtraction] = Field(default_factory=list)


class ChecklistItem(BaseModel):
    check_id: str
    category: PolicyCategory
    check: str
    obligation: Obligation
    policy_id: str
    review_status: ReviewStatus
    source: str


class ComplianceChecklist(BaseModel):
    generated_at: datetime = Field(default_factory=utc_now)
    items: list[ChecklistItem] = Field(default_factory=list)
    coverage: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
