"""Project and project-input records."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from ..knowledge.models import FileType, utc_now

InputType = Literal[
    "rfp",
    "rfi",
    "brd",
    "frd",
    "technical",
    "meeting_notes",
    "email",
    "description",
    "other",
    "clarification_answer",  # created by `sow analyze answer`, not uploaded
]
INPUT_TYPES: tuple[str, ...] = InputType.__args__  # type: ignore[attr-defined]
UPLOADABLE_INPUT_TYPES: tuple[str, ...] = tuple(t for t in INPUT_TYPES if t != "clarification_answer")


class ProjectInput(BaseModel):
    input_id: str  # IN-001, IN-002 ... never reused within a project
    file_name: str
    file_type: FileType
    input_type: InputType
    sha256: str
    size_bytes: int
    stored_path: str
    title: str | None = None
    provided_by: str | None = None
    answers_question: str | None = None  # for clarification_answer inputs: the question text answered
    added_at: datetime = Field(default_factory=utc_now)
    warnings: list[str] = Field(default_factory=list)


class Project(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    project_id: str
    name: str
    created_at: datetime = Field(default_factory=utc_now)
    next_input_number: int = 1
    inputs: list[ProjectInput] = Field(default_factory=list)

    def get_input(self, input_id: str) -> ProjectInput | None:
        return next((i for i in self.inputs if i.input_id == input_id), None)
