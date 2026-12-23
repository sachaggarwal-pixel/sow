"""Chroma vector index of document chunks, with metadata filtering."""

from pathlib import Path

import chromadb
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings
from pydantic import BaseModel

from .models import Chunk, SourceLocation


class IndexMismatchError(RuntimeError):
    """The index was built with a different embedding model than the one configured now."""


class RetrievalHit(BaseModel):
    chunk_id: str
    text: str
    score: float  # cosine similarity, higher is closer
    source: SourceLocation


def _where(doc_types: list[str] | None, document_ids: list[str] | None) -> dict | None:
    clauses = []
    if doc_types:
        clauses.append({"doc_type": {"$in": list(doc_types)}})
    if document_ids:
        clauses.append({"document_id": {"$in": list(document_ids)}})
    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


class KnowledgeIndex:
    def __init__(self, persist_dir: Path, embeddings: Embeddings, collection_name: str):
        # Chroma caches clients by the path string as given, so a relative path would be
        # shared by every working directory in one process. Always use the absolute path.
        persist_dir = persist_dir.resolve()
        persist_dir.mkdir(parents=True, exist_ok=True)
        self._store = Chroma(
            collection_name=collection_name,
            embedding_function=embeddings,
            persist_directory=str(persist_dir),
            client_settings=chromadb.config.Settings(
                anonymized_telemetry=False, is_persistent=True, persist_directory=str(persist_dir)
            ),
            collection_metadata={"hnsw:space": "cosine"},
        )
        self._embeddings = embeddings
        self._persist_dir = persist_dir
        self._checked = False

    def ensure_compatible(self) -> None:
        """Fail clearly, before anything is changed, if stored vectors have a different size.

        Vectors from different embedding models cannot be compared, and Chroma would
        otherwise fail mid-operation with a low-level dimension error.
        """
        if self._checked:
            return
        stored = self._store.get(limit=1, include=["embeddings"]).get("embeddings")
        if stored is not None and len(stored) > 0:
            stored_dims = len(stored[0])
            current_dims = len(self._embeddings.embed_query("dimension check"))
            if stored_dims != current_dims:
                raise IndexMismatchError(
                    f"The knowledge index in {self._persist_dir} was built with a different embedding "
                    f"model ({stored_dims}-dimensional vectors; the configured model gives {current_dims}). "
                    "Switch SOW_EMBEDDING_PROVIDER back to the model that built it, or use a separate "
                    "SOW_DATA_DIR for the new model. Nothing was changed."
                )
        self._checked = True

    def upsert(self, chunks: list[Chunk]) -> None:
        """Add or replace chunks. Chunk IDs are deterministic, so re-ingesting is idempotent."""
        if not chunks:
            return
        self.ensure_compatible()
        self._store.add_texts(
            texts=[c.text for c in chunks],
            metadatas=[c.metadata() for c in chunks],
            ids=[c.chunk_id for c in chunks],
        )

    def delete_document(self, document_id: str) -> int:
        ids = self._store.get(where={"document_id": document_id}, include=[])["ids"]
        if ids:
            self._store.delete(ids=ids)
        return len(ids)

    def count(self, document_id: str | None = None) -> int:
        where = {"document_id": document_id} if document_id else None
        return len(self._store.get(where=where, include=[])["ids"])

    def search(
        self,
        query: str,
        k: int = 5,
        doc_types: list[str] | None = None,
        document_ids: list[str] | None = None,
    ) -> list[RetrievalHit]:
        if not query.strip():
            return []
        self.ensure_compatible()
        results = self._store.similarity_search_with_score(query, k=k, filter=_where(doc_types, document_ids))
        hits = []
        for doc, distance in results:
            meta = doc.metadata
            section = meta.get("section_path") or ""
            hits.append(
                RetrievalHit(
                    chunk_id=str(meta.get("chunk_id", doc.id or "")),
                    text=doc.page_content,
                    score=round(1.0 - float(distance), 4),
                    source=SourceLocation(
                        document_id=str(meta["document_id"]),
                        file_name=str(meta["file_name"]),
                        doc_type=meta["doc_type"],
                        page=int(meta["page"]) if "page" in meta else None,
                        section_path=section.split(" > ") if section else [],
                    ),
                )
            )
        return hits
