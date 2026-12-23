"""JSON persistence for the document registry and the SOP policy file."""

import os
import tempfile
from pathlib import Path

from pydantic import BaseModel

from .models import (
    DocumentRecord,
    DocumentType,
    ExtractionMethod,
    PolicyItem,
    RejectedExtraction,
    ReviewStatus,
    SOPPolicy,
    SourceDocumentRef,
    utc_now,
)


def write_json_atomic(path: Path, model: BaseModel) -> None:
    """Write to a temp file then rename, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(model.model_dump_json(indent=2))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class _RegistryFile(BaseModel):
    documents: dict[str, DocumentRecord] = {}


class DocumentRegistry:
    """Which documents are in the knowledge base."""

    def __init__(self, path: Path):
        self.path = path
        self._data = (
            _RegistryFile.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else _RegistryFile()
        )

    def all(self) -> list[DocumentRecord]:
        return sorted(self._data.documents.values(), key=lambda r: r.ingested_at)

    def get(self, document_id: str) -> DocumentRecord | None:
        return self._data.documents.get(document_id)

    def find_by_name(self, file_name: str, doc_type: DocumentType) -> list[DocumentRecord]:
        return [r for r in self._data.documents.values() if r.file_name == file_name and r.doc_type == doc_type]

    def has_type(self, doc_type: DocumentType) -> bool:
        return any(r.doc_type == doc_type for r in self._data.documents.values())

    def add(self, record: DocumentRecord) -> None:
        self._data.documents[record.document_id] = record

    def remove(self, document_id: str) -> DocumentRecord | None:
        return self._data.documents.pop(document_id, None)

    def save(self) -> None:
        write_json_atomic(self.path, self._data)


class PolicyStore:
    """The structured SOP policy (sop_policy.json)."""

    def __init__(self, path: Path):
        self.path = path
        self.policy = SOPPolicy.model_validate_json(path.read_text(encoding="utf-8")) if path.exists() else SOPPolicy()

    def items(
        self,
        categories: list[str] | None = None,
        statuses: list[ReviewStatus] | None = None,
    ) -> list[PolicyItem]:
        return [
            item
            for item in self.policy.items
            if (not categories or item.category in categories) and (not statuses or item.review_status in statuses)
        ]

    def replace_document_items(
        self,
        ref: SourceDocumentRef,
        items: list[PolicyItem],
        rejected: list[RejectedExtraction],
        method: ExtractionMethod,
    ) -> None:
        """Replace one document's items from one extraction method.

        A human review decision survives re-extraction when the same item
        (same category, document and quote) is extracted again.
        """
        previous = {
            i.policy_id: i.review_status
            for i in self.policy.items
            if i.source.document_id == ref.document_id and i.extraction_method == method
        }
        kept = [
            i
            for i in self.policy.items
            if not (i.source.document_id == ref.document_id and i.extraction_method == method)
        ]
        for item in items:
            if item.policy_id in previous:
                item.review_status = previous[item.policy_id]
        self.policy.items = kept + items
        if method == "llm_extraction":
            self.policy.rejected = [r for r in self.policy.rejected if r.document_id != ref.document_id] + rejected
        if all(d.document_id != ref.document_id for d in self.policy.source_documents):
            self.policy.source_documents.append(ref)
        self.policy.updated_at = utc_now()

    def remove_document(self, document_id: str) -> int:
        before = len(self.policy.items)
        self.policy.items = [i for i in self.policy.items if i.source.document_id != document_id]
        self.policy.rejected = [r for r in self.policy.rejected if r.document_id != document_id]
        self.policy.source_documents = [d for d in self.policy.source_documents if d.document_id != document_id]
        self.policy.updated_at = utc_now()
        return before - len(self.policy.items)

    def set_review_status(self, policy_id: str, status: ReviewStatus) -> PolicyItem:
        for item in self.policy.items:
            if item.policy_id == policy_id:
                item.review_status = status
                self.policy.updated_at = utc_now()
                return item
        raise KeyError(policy_id)

    def save(self) -> None:
        write_json_atomic(self.path, self.policy)
