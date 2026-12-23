"""Shared helpers for grounding LLM output in source documents.

Every agent that reads documents uses these to (1) split text into sections,
(2) wrap untrusted text so it cannot pose as instructions, and (3) accept an
extracted item only if its quote appears verbatim in the source.
"""

import re
from dataclasses import dataclass, field

from .knowledge.models import DocumentBlock
from .knowledge.normalize import normalize_for_match

MIN_QUOTE_CHARS = 12


@dataclass
class Section:
    label: str
    blocks: list[DocumentBlock] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(b.text for b in self.blocks)


def split_sections(blocks: list[DocumentBlock], max_chars: int) -> list[Section]:
    """Split at headings, and also whenever a section grows beyond max_chars."""
    sections: list[Section] = []
    current: Section | None = None
    size = 0
    for block in blocks:
        label = " > ".join(block.section_path) or "(document start)"
        starts_new = current is None or block.kind == "heading" or size + len(block.text) > max_chars
        if starts_new and current is not None and current.blocks:
            sections.append(current)
        if starts_new:
            current, size = Section(label=label), 0
        assert current is not None
        current.blocks.append(block)
        size += len(block.text) + 1
    if current is not None and current.blocks:
        sections.append(current)
    return sections


_TAG = re.compile(r"<(/?)(document|extracted_items)", re.IGNORECASE)


def escape_untrusted(text: str) -> str:
    """Stop untrusted text from opening or closing our wrapper tags."""
    return _TAG.sub(lambda m: f"&lt;{m.group(1)}{m.group(2)}", text)


def wrap_document(text: str, **attributes: str) -> str:
    attrs = " ".join(f'{key}="{escape_untrusted(value)}"' for key, value in attributes.items())
    return f"<document {attrs}>\n{escape_untrusted(text)}\n</document>"


def quote_problem(quote: str, source_norm: str) -> str | None:
    """Return why a quote cannot be accepted, or None if it is found verbatim."""
    quote_norm = normalize_for_match(quote)
    if len(quote_norm) < MIN_QUOTE_CHARS:
        return "quote too short to verify"
    if quote_norm not in source_norm:
        return "quote not found verbatim in the source section"
    return None


def locate_block(quote: str, section: Section) -> DocumentBlock:
    """The block containing the start of the quote (falls back to the section's first block)."""
    probe = normalize_for_match(quote)[:60]
    for block in section.blocks:
        if probe in normalize_for_match(block.text):
            return block
    return section.blocks[0]
