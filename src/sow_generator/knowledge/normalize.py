"""Text normalisation shared by loaders and quote verification."""

import re
import unicodedata
from collections import Counter

_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
                         "\u2013": "-", "\u2014": "-", "\u00a0": " "})
_PAGE_NUMBER = re.compile(r"^(page\s*)?\d{1,4}(\s*(of|/)\s*\d{1,4})?$", re.IGNORECASE)


def normalize_text(text: str) -> str:
    """Clean extracted text without changing its meaning."""
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = text.translate(_QUOTES)
    # Re-join words hyphenated across a line break: "docu-\nment" -> "document".
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def normalize_for_match(text: str) -> str:
    """Aggressive form used only to compare a quote against its source."""
    text = normalize_text(text).lower()
    return re.sub(r"\s+", " ", text).strip()


def remove_repeated_page_lines(pages: list[list[str]], min_pages: int = 3, ratio: float = 0.6) -> list[list[str]]:
    """Drop running headers, footers and bare page numbers from PDF pages.

    A line counts as a header/footer when it appears in the first or last two
    lines of at least `ratio` of the pages. Needs `min_pages` pages to judge.
    """
    cleaned = [[line for line in page if not _PAGE_NUMBER.match(line.strip())] for page in pages]
    if len(cleaned) < min_pages:
        return cleaned
    edge_counts: Counter[str] = Counter()
    for page in cleaned:
        edges = {line.strip() for line in page[:2] + page[-2:] if line.strip()}
        edge_counts.update(edges)
    threshold = max(2, int(len(cleaned) * ratio))
    repeated = {line for line, count in edge_counts.items() if count >= threshold}
    return [[line for line in page if line.strip() not in repeated] for page in cleaned]
