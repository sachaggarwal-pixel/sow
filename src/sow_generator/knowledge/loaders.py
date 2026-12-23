"""Load PDF, DOCX, TXT, Markdown and email files into ordered, normalised blocks with page/section locations."""

import email
import email.policy
import re
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .models import DocumentBlock, DocumentType, FileType, LoadedDocument
from .normalize import normalize_text, remove_repeated_page_lines


class DocumentLoadError(ValueError):
    """The document could not be read. The message is safe to show the user."""


# "3 Scope", "3.2 Deliverables", "3.2. Deliverables" - short, no trailing sentence punctuation.
_NUMBERED_HEADING = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,4})\.?\s+([A-Z][^\n]{0,98})$")
_BULLET = re.compile(r"^([\u2022\u25cf\u25aa\-\*]|\(?[a-z0-9]{1,3}[\)\.])\s+\S")
_DOCX_HEADING_STYLE = re.compile(r"^Heading (\d)$")


ExtractedContent = tuple[list[DocumentBlock], str | None, int | None, list[str]]


def extract_content(path: Path, file_type: FileType, file_name: str) -> ExtractedContent:
    """Read any supported file into (blocks, title, page_count, warnings)."""
    loaders = {"pdf": _load_pdf, "docx": _load_docx, "txt": _load_text, "md": _load_markdown,
               "eml": _load_eml, "msg": _load_msg}
    return loaders[file_type](path, file_name)


def load_document(
    path: Path,
    *,
    file_type: FileType,
    document_id: str,
    file_name: str,
    doc_type: DocumentType,
    sha256: str,
) -> LoadedDocument:
    blocks, title, page_count, warnings = extract_content(path, file_type, file_name)
    return LoadedDocument(
        document_id=document_id,
        file_name=file_name,
        file_type=file_type,
        doc_type=doc_type,
        sha256=sha256,
        size_bytes=path.stat().st_size,
        title=title,
        page_count=page_count,
        blocks=blocks,
        warnings=warnings,
    )


def _update_path(stack: list[str], level: int, title: str) -> list[str]:
    return stack[: max(level - 1, 0)] + [title]


def _is_pdf_heading(line: str) -> tuple[int, str] | None:
    match = _NUMBERED_HEADING.match(line)
    if not match:
        return None
    number, rest = match.groups()
    if rest.rstrip()[-1:] in ".;,:" or len(rest.split()) > 12:
        return None  # reads like a numbered sentence, not a heading
    return number.count(".") + 1, line


def _load_pdf(path: Path, file_name: str):
    try:
        reader = PdfReader(path)
    except (PdfReadError, OSError, ValueError) as exc:
        raise DocumentLoadError(f"{file_name}: unreadable PDF ({exc.__class__.__name__})") from exc
    if reader.is_encrypted:
        raise DocumentLoadError(f"{file_name}: encrypted PDFs are not supported. Remove the password and retry.")

    raw_pages: list[list[str]] = []
    for page in reader.pages:
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # pypdf raises many types on malformed pages
            raise DocumentLoadError(f"{file_name}: failed to extract text ({exc.__class__.__name__})") from exc
        raw_pages.append(normalize_text(text).split("\n"))
    pages = remove_repeated_page_lines(raw_pages)

    blocks: list[DocumentBlock] = []
    warnings: list[str] = []
    stack: list[str] = []
    for page_no, lines in enumerate(pages, start=1):
        if not any(line.strip() for line in lines):
            warnings.append(f"Page {page_no} has no extractable text (scanned image?)")
            continue
        paragraph: list[str] = []

        def flush() -> None:
            if paragraph:
                blocks.append(DocumentBlock(kind="paragraph", text=" ".join(paragraph),
                                            page=page_no, section_path=list(stack)))
                paragraph.clear()

        for raw in lines:
            line = raw.strip()
            if not line:
                flush()
                continue
            heading = _is_pdf_heading(line)
            if heading:
                flush()
                level, title = heading
                stack = _update_path(stack, level, title)
                blocks.append(DocumentBlock(kind="heading", text=title, level=level,
                                            page=page_no, section_path=list(stack)))
            elif _BULLET.match(line):
                flush()
                blocks.append(DocumentBlock(kind="list_item", text=line, page=page_no, section_path=list(stack)))
            else:
                paragraph.append(line)
        flush()

    title = None
    try:
        title = (reader.metadata.title or None) if reader.metadata else None
    except Exception:
        title = None
    return blocks, title, len(reader.pages), warnings


def _table_text(table: Table) -> str:
    rows = []
    for row in table.rows:
        cells, seen = [], set()
        for cell in row.cells:
            if id(cell._tc) in seen:  # horizontally merged cells repeat the same element
                continue
            seen.add(id(cell._tc))
            cells.append(normalize_text(cell.text).replace("\n", " "))
        if any(cells):
            rows.append(" | ".join(cells))
    return "\n".join(rows)


def _load_docx(path: Path, file_name: str):
    try:
        document = docx.Document(str(path))
    except Exception as exc:  # python-docx raises KeyError, ValueError, PackageNotFoundError...
        raise DocumentLoadError(f"{file_name}: unreadable DOCX ({exc.__class__.__name__})") from exc

    blocks: list[DocumentBlock] = []
    stack: list[str] = []
    title = document.core_properties.title or None
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            text = _table_text(item)
            if text:
                blocks.append(DocumentBlock(kind="table", text=text, section_path=list(stack)))
            continue
        assert isinstance(item, Paragraph)
        text = normalize_text(item.text)
        if not text:
            continue
        style = item.style.name if item.style is not None else ""
        match = _DOCX_HEADING_STYLE.match(style)
        if style == "Title":
            title = title or text
            blocks.append(DocumentBlock(kind="paragraph", text=text, section_path=list(stack)))
        elif match:
            level = int(match.group(1))
            stack = _update_path(stack, level, text)
            blocks.append(DocumentBlock(kind="heading", text=text, level=level, section_path=list(stack)))
        elif "list" in style.lower():
            blocks.append(DocumentBlock(kind="list_item", text=text, section_path=list(stack)))
        else:
            blocks.append(DocumentBlock(kind="paragraph", text=text, section_path=list(stack)))
    return blocks, title, None, []


# ---- Plain text, Markdown and email (project inputs) ----

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")


def read_text_file(path: Path) -> tuple[str, list[str]]:
    """Decode text as UTF-8 (with or without BOM), falling back to Windows-1252."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig"), []
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace"), ["File is not UTF-8; decoded as Windows-1252."]


def _text_blocks(text: str, *, markdown: bool, base_path: list[str] | None = None) -> list[DocumentBlock]:
    """Paragraphs split on blank lines; headings from Markdown '#' or numbered lines."""
    blocks: list[DocumentBlock] = []
    stack: list[str] = list(base_path or [])
    base_depth = len(stack)
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            blocks.append(DocumentBlock(kind="paragraph", text=" ".join(paragraph), section_path=list(stack)))
            paragraph.clear()

    for raw in normalize_text(text).split("\n"):
        line = raw.strip()
        if not line:
            flush()
            continue
        heading: tuple[int, str] | None = None
        md = _MD_HEADING.match(line) if markdown else None
        if md:
            heading = (len(md.group(1)), md.group(2).strip())
        elif not markdown:
            heading = _is_pdf_heading(line)
        if heading:
            flush()
            level, title = heading
            stack = stack[: base_depth + max(level - 1, 0)] + [title]
            blocks.append(DocumentBlock(kind="heading", text=title, level=level, section_path=list(stack)))
        elif _BULLET.match(line):
            flush()
            blocks.append(DocumentBlock(kind="list_item", text=line, section_path=list(stack)))
        else:
            paragraph.append(line)
    flush()
    return blocks


def _load_text(path: Path, file_name: str):
    text, warnings = read_text_file(path)
    return _text_blocks(text, markdown=False), None, None, warnings


def _load_markdown(path: Path, file_name: str):
    text, warnings = read_text_file(path)
    blocks = _text_blocks(text, markdown=True)
    title = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), None)
    return blocks, title, None, warnings


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4"):
            self.parts.append("\n\n" if tag != "br" else "\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _HTMLText()
    parser.feed(markup)
    return "".join(parser.parts)


def _email_blocks(subject: str, headers: dict[str, str], body: str, attachments: list[str]):
    section = [f"Email: {subject}" if subject else "Email"]
    header_text = "\n".join(f"{k}: {v}" for k, v in headers.items() if v)
    blocks = [DocumentBlock(kind="heading", text=section[0], level=1, section_path=section)]
    if header_text:
        blocks.append(DocumentBlock(kind="paragraph", text=header_text, section_path=section))
    blocks += _text_blocks(body, markdown=False, base_path=section)
    warnings = []
    if attachments:
        warnings.append("Attachments are not analysed; add them as separate inputs: " + ", ".join(attachments))
    title = f"{subject} ({headers.get('Date', '')})".strip() if subject else None
    return blocks, title, warnings


def _load_eml(path: Path, file_name: str):
    try:
        message = BytesParser(policy=email.policy.default).parsebytes(path.read_bytes())
    except Exception as exc:
        raise DocumentLoadError(f"{file_name}: unreadable email ({exc.__class__.__name__})") from exc
    part = message.get_body(preferencelist=("plain", "html"))
    body = ""
    if part is not None:
        content = part.get_content()
        body = html_to_text(content) if part.get_content_type() == "text/html" else content
    attachments = [a.get_filename() or "unnamed" for a in message.iter_attachments()]
    headers = {k: str(message.get(k, "")) for k in ("From", "To", "Cc", "Date", "Subject")}
    blocks, title, warnings = _email_blocks(str(message.get("Subject", "")), headers, body, attachments)
    return blocks, title, None, warnings


def _load_msg(path: Path, file_name: str):
    import extract_msg

    try:
        msg = extract_msg.openMsg(str(path))
    except Exception as exc:
        raise DocumentLoadError(f"{file_name}: unreadable Outlook message ({exc.__class__.__name__})") from exc
    try:
        body = msg.body or ""
        if not body.strip() and getattr(msg, "htmlBody", None):
            html = msg.htmlBody
            body = html_to_text(html.decode("utf-8", errors="replace") if isinstance(html, bytes) else html)
        headers = {"From": msg.sender or "", "To": msg.to or "", "Cc": msg.cc or "",
                   "Date": str(msg.date or ""), "Subject": msg.subject or ""}
        attachments = [getattr(a, "longFilename", None) or getattr(a, "shortFilename", None) or "unnamed"
                       for a in (msg.attachments or [])]
        blocks, title, warnings = _email_blocks(msg.subject or "", headers, body, attachments)
    finally:
        msg.close()
    return blocks, title, None, warnings
