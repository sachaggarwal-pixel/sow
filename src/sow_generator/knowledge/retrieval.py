"""Hybrid retrieval: structured policy lookup plus semantic passage search, with citations.

This is the interface later agents (requirement analysis, SOW writer, reviewer)
use to ask "what do our SOPs say about X?".
"""

import re

from pydantic import BaseModel, Field

from .models import PolicyItem, ReviewStatus
from .storage import DocumentRegistry, PolicyStore
from .vector_store import KnowledgeIndex, RetrievalHit

NO_SOP_WARNING = (
    "No organisational SOP documents have been ingested. No organisational policy is available; "
    "do not substitute generic SOW practice."
)
_WORD = re.compile(r"[a-z0-9]{3,}")
_STOPWORDS = {
    "the", "and", "for", "are", "was", "were", "with", "that", "this", "from", "into", "what", "which", "who",
    "whom", "how", "when", "where", "why", "does", "did", "has", "have", "had", "must", "shall", "should",
    "will", "can", "may", "any", "all", "our", "your", "their", "its", "not", "but", "about", "before", "after",
}


class KnowledgeContext(BaseModel):
    query: str
    policies: list[PolicyItem] = Field(default_factory=list)
    passages: list[RetrievalHit] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower())) - _STOPWORDS


def _keyword_score(query_words: set[str], item: PolicyItem) -> int:
    # Title and the verbatim quote only: generated requirement text would add noise.
    return len(query_words & _words(f"{item.title} {item.source_quote}"))


class KnowledgeRetriever:
    def __init__(self, index: KnowledgeIndex, policies: PolicyStore, registry: DocumentRegistry):
        self._index = index
        self._policies = policies
        self._registry = registry

    def retrieve(
        self,
        query: str,
        *,
        k: int = 5,
        doc_types: list[str] | None = None,
        categories: list[str] | None = None,
        include_unconfirmed: bool = True,
        max_policies: int = 20,
    ) -> KnowledgeContext:
        statuses: list[ReviewStatus] = ["confirmed", "pending_confirmation"] if include_unconfirmed else ["confirmed"]
        candidates = self._policies.items(categories=categories, statuses=statuses)
        words = _words(query)
        scored = [(_keyword_score(words, item), item) for item in candidates]
        if categories:
            # A category lookup returns the whole category, most relevant first.
            ranked = [item for _, item in sorted(scored, key=lambda pair: -pair[0])]
        else:
            ranked = [item for score, item in sorted(scored, key=lambda pair: -pair[0]) if score > 0]

        context = KnowledgeContext(
            query=query,
            policies=ranked[:max_policies],
            passages=self._index.search(query, k=k, doc_types=doc_types),
        )
        if not self._registry.has_type("sop"):
            context.warnings.append(NO_SOP_WARNING)
        pending = sum(1 for p in context.policies if p.review_status == "pending_confirmation")
        if pending:
            context.warnings.append(f"{pending} returned policy item(s) are not yet confirmed by a reviewer.")
        return context

    def examples(self, query: str, k: int = 3) -> list[RetrievalHit]:
        """Passages from historical approved SOWs, for style and precedent only."""
        return self._index.search(query, k=k, doc_types=["historical_sow"])
