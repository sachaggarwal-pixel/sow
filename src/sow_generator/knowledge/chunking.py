"""Split loaded documents into retrieval chunks that keep exact page and section references."""

from itertools import groupby

from langchain_text_splitters import RecursiveCharacterTextSplitter

from .models import Chunk, DocumentBlock, LoadedDocument


def chunk_document(doc: LoadedDocument, chunk_size: int, chunk_overlap: int) -> list[Chunk]:
    """Group blocks by (section, page), then split long groups.

    Chunks never cross a section or page boundary, so every chunk has one
    unambiguous source location. Each chunk starts with its section breadcrumb
    so the embedding carries the heading context.
    """
    if chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be smaller than chunk_size")
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " ", ""],
    )

    def key(block: DocumentBlock) -> tuple[tuple[str, ...], int | None]:
        return tuple(block.section_path), block.page

    chunks: list[Chunk] = []
    for (section, page), group in groupby(doc.blocks, key=key):
        body = "\n".join(b.text for b in group if b.kind != "heading" and b.text.strip())
        if not body:
            continue
        breadcrumb = f"Section: {' > '.join(section)}\n" if section else ""
        for piece in splitter.split_text(body):
            index = len(chunks)
            chunks.append(
                Chunk(
                    chunk_id=f"{doc.document_id}-{index:05d}",
                    document_id=doc.document_id,
                    file_name=doc.file_name,
                    doc_type=doc.doc_type,
                    chunk_index=index,
                    text=breadcrumb + piece,
                    page=page,
                    section_path=list(section),
                )
            )
    return chunks
