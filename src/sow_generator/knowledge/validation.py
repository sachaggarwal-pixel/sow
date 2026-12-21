"""Input file validation: type by content, size limits and path containment."""

import zipfile
from pathlib import Path

from .models import FileType

ALLOWED_EXTENSIONS: dict[str, FileType] = {".pdf": "pdf", ".docx": "docx"}


class FileValidationError(ValueError):
    """The file must not be processed. The message is safe to show the user."""


def validate_source_file(path: Path, max_bytes: int, max_docx_uncompressed_bytes: int) -> FileType:
    """Check that `path` is a real PDF or DOCX within the size limits.

    The extension must match the file's actual content, so a renamed file
    (for example a script saved as .pdf) is rejected.
    """
    if not path.exists():
        raise FileValidationError(f"File not found: {path.name}")
    if not path.is_file():
        raise FileValidationError(f"Not a regular file: {path.name}")

    suffix = path.suffix.lower()
    if suffix == ".doc":
        raise FileValidationError(
            f"{path.name}: legacy .doc files are not supported. Save it as .docx and retry."
        )
    if suffix not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise FileValidationError(f"{path.name}: unsupported file type. Allowed: {allowed}")
    file_type = ALLOWED_EXTENSIONS[suffix]

    size = path.stat().st_size
    if size == 0:
        raise FileValidationError(f"{path.name}: file is empty")
    if size > max_bytes:
        raise FileValidationError(
            f"{path.name}: {size / 1_048_576:.1f} MB exceeds the {max_bytes / 1_048_576:.0f} MB limit"
        )

    if file_type == "pdf":
        with path.open("rb") as fh:
            if not fh.read(1024).lstrip().startswith(b"%PDF-"):
                raise FileValidationError(f"{path.name}: content is not a PDF")
    else:
        _check_docx(path, max_docx_uncompressed_bytes)
    return file_type


def _check_docx(path: Path, max_uncompressed: int) -> None:
    if not zipfile.is_zipfile(path):
        raise FileValidationError(f"{path.name}: content is not a DOCX (not a ZIP package)")
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            total = sum(info.file_size for info in zf.infolist())
    except zipfile.BadZipFile as exc:
        raise FileValidationError(f"{path.name}: corrupt DOCX package") from exc
    if "word/document.xml" not in names or "[Content_Types].xml" not in names:
        raise FileValidationError(f"{path.name}: ZIP file is not a Word document")
    if total > max_uncompressed:
        raise FileValidationError(f"{path.name}: uncompressed content too large (possible ZIP bomb)")


def ensure_within(base: Path, target: Path) -> Path:
    """Resolve `target` and require it to stay inside `base` (blocks ../ escapes)."""
    base_resolved = base.resolve()
    resolved = target.resolve()
    if not resolved.is_relative_to(base_resolved):
        raise FileValidationError(f"Path escapes the working directory: {target}")
    return resolved
