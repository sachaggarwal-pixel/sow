"""Project workspaces under data/projects/<project_id>/.

    project.json            project and input registry
    inputs/IN-001.<ext>     isolated copies of the input files
    analysis/               analysis outputs (requirements_analysis.json / .md)

Every path is checked to stay inside its project folder.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..knowledge.loaders import DocumentLoadError, extract_content
from ..knowledge.models import DocumentBlock
from ..knowledge.storage import write_json_atomic
from ..knowledge.validation import PROJECT_INPUT_EXTENSIONS, FileValidationError, ensure_within, validate_source_file
from ..logging_config import AuditLog
from .models import InputType, Project, ProjectInput

PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")


class ProjectError(ValueError):
    """A user-correctable problem with a project command. Safe to show."""


@dataclass
class AddInputResult:
    file_name: str
    status: str  # "added" | "unchanged" | "failed"
    input_id: str | None = None
    warnings: list[str] | None = None
    error: str | None = None


class ProjectWorkspace:
    def __init__(self, settings: Settings):
        settings.ensure_dirs()
        self.settings = settings
        self.root = settings.projects_dir
        self.audit = AuditLog(settings.audit_log_path)

    # ---- paths ----

    def project_dir(self, project_id: str) -> Path:
        if not PROJECT_ID.match(project_id):
            raise ProjectError(
                "Project IDs use 3-64 lowercase letters, digits and hyphens, e.g. 'acme-crm-2027'."
            )
        return ensure_within(self.root, self.root / project_id)

    def analysis_dir(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "analysis"

    def _project_file(self, project_id: str) -> Path:
        return self.project_dir(project_id) / "project.json"

    # ---- projects ----

    def create(self, project_id: str, name: str) -> Project:
        folder = self.project_dir(project_id)
        if (folder / "project.json").exists():
            raise ProjectError(f"Project '{project_id}' already exists.")
        if not name.strip():
            raise ProjectError("Project name must not be empty.")
        (folder / "inputs").mkdir(parents=True, exist_ok=True)
        (folder / "analysis").mkdir(exist_ok=True)
        project = Project(project_id=project_id, name=name.strip())
        self.save(project)
        self.audit.record("project_created", project_id=project_id)
        return project

    def load(self, project_id: str) -> Project:
        path = self._project_file(project_id)
        if not path.exists():
            raise ProjectError(f"Project '{project_id}' not found. Create it with: sow project create {project_id}")
        return Project.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, project: Project) -> None:
        write_json_atomic(self._project_file(project.project_id), project)

    def list_projects(self) -> list[Project]:
        return [Project.model_validate_json(p.read_text(encoding="utf-8"))
                for p in sorted(self.root.glob("*/project.json"))]

    # ---- inputs ----

    def add_inputs(self, project_id: str, path: Path, input_type: InputType,
                   provided_by: str | None = None) -> list[AddInputResult]:
        if path.is_dir():
            files = sorted(p for p in path.rglob("*")
                           if p.is_file() and p.suffix.lower() in PROJECT_INPUT_EXTENSIONS)
            if not files:
                return [AddInputResult(file_name=str(path), status="failed", error="No supported files found")]
            return [self.add_input(project_id, f, input_type, provided_by) for f in files]
        return [self.add_input(project_id, path, input_type, provided_by)]

    def add_input(self, project_id: str, path: Path, input_type: InputType,
                  provided_by: str | None = None) -> AddInputResult:
        project = self.load(project_id)
        try:
            file_type = validate_source_file(path, self.settings.max_file_bytes,
                                             self.settings.max_docx_uncompressed_mb * 1024 * 1024,
                                             allowed=PROJECT_INPUT_EXTENSIONS)
            return self._store(project, path.name, path.read_bytes(), file_type, input_type, provided_by)
        except (FileValidationError, DocumentLoadError) as exc:
            self.audit.record("project_input_rejected", project_id=project_id, file_name=path.name, reason=str(exc))
            return AddInputResult(file_name=path.name, status="failed", error=str(exc))

    def add_generated_input(self, project_id: str, file_name: str, text: str, input_type: InputType,
                            provided_by: str | None, answers_question: str | None = None) -> ProjectInput:
        """Store text produced inside the system (e.g. a clarification answer) as a Markdown input."""
        project = self.load(project_id)
        result = self._store(project, file_name, text.encode("utf-8"), "md", input_type, provided_by)
        if result.status == "unchanged":
            raise ProjectError(f"An identical input already exists ({result.input_id}).")
        project = self.load(project_id)
        found = project.get_input(result.input_id or "")
        assert found is not None
        if answers_question:
            found.answers_question = answers_question
            self.save(project)
        return found

    def _store(self, project: Project, file_name: str, data: bytes, file_type, input_type: InputType,
               provided_by: str | None) -> AddInputResult:
        sha256 = hashlib.sha256(data).hexdigest()
        duplicate = next((i for i in project.inputs if i.sha256 == sha256), None)
        if duplicate:
            return AddInputResult(file_name=file_name, status="unchanged", input_id=duplicate.input_id)

        input_id = f"IN-{project.next_input_number:03d}"
        inputs_dir = self.project_dir(project.project_id) / "inputs"
        stored = ensure_within(inputs_dir, inputs_dir / f"{input_id}.{file_type}")
        stored.write_bytes(data)
        try:
            blocks, title, _, warnings = extract_content(stored, file_type, file_name)
            if not any(b.text.strip() for b in blocks):
                raise DocumentLoadError(f"{file_name}: no extractable text (scanned document? OCR is not supported)")
        except Exception:
            stored.unlink(missing_ok=True)
            raise

        record = ProjectInput(input_id=input_id, file_name=file_name, file_type=file_type, input_type=input_type,
                              sha256=sha256, size_bytes=len(data), stored_path=str(stored), title=title,
                              provided_by=provided_by, warnings=warnings)
        project.inputs.append(record)
        project.next_input_number += 1
        self.save(project)
        self.audit.record("project_input_added", project_id=project.project_id, input_id=input_id,
                          file_name=file_name, input_type=input_type, sha256=sha256)
        return AddInputResult(file_name=file_name, status="added", input_id=input_id, warnings=warnings)

    def remove_input(self, project_id: str, input_id: str) -> ProjectInput:
        project = self.load(project_id)
        record = project.get_input(input_id)
        if record is None:
            raise ProjectError(f"Input '{input_id}' not found in project '{project_id}'.")
        project.inputs = [i for i in project.inputs if i.input_id != input_id]
        stored = ensure_within(self.project_dir(project_id) / "inputs", Path(record.stored_path))
        stored.unlink(missing_ok=True)
        self.save(project)
        self.audit.record("project_input_removed", project_id=project_id, input_id=input_id)
        return record

    def input_blocks(self, project_id: str, record: ProjectInput) -> list[DocumentBlock]:
        stored = ensure_within(self.project_dir(project_id) / "inputs", Path(record.stored_path))
        blocks, _, _, _ = extract_content(stored, record.file_type, record.file_name)
        return blocks
