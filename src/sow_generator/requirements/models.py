"""Requirement analysis records and the schemas the model fills in.

Classification rules enforced in code (not left to the model):
* explicit  - stated in an input; must carry at least one verified verbatim quote.
* inferred  - derived from explicit items; must name them in derived_from.
* proposed  - suggested by the analyst agent; never presented as a business requirement.
Inferred and proposed items always need business confirmation.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from ..knowledge.models import utc_now
from ..projects.models import InputType

Classification = Literal["explicit", "inferred", "proposed"]
Confirmation = Literal["stated_in_input", "requires_business_confirmation"]
RequirementType = Literal["business", "functional", "non_functional", "constraint"]
QuestionPriority = Literal["blocking", "important", "nice_to_have"]
TBC = "To Be Confirmed"


# ---------------------------------------------------------------------------
# Stored records
# ---------------------------------------------------------------------------

class Evidence(BaseModel):
    input_id: str
    file_name: str
    input_type: InputType
    page: int | None = None
    section_path: list[str] = Field(default_factory=list)
    quote: str

    def label(self) -> str:
        parts = [f"{self.input_id} {self.file_name}"]
        if self.page is not None:
            parts.append(f"p. {self.page}")
        if self.section_path:
            parts.append("section " + " > ".join(self.section_path))
        return ", ".join(parts)


class BusinessObjective(BaseModel):
    id: str
    statement: str
    evidence: list[Evidence]


class Stakeholder(BaseModel):
    id: str
    name_or_role: str
    description: str
    evidence: list[Evidence]


class BusinessProcess(BaseModel):
    id: str
    name: str
    description: str
    evidence: list[Evidence]


class Requirement(BaseModel):
    id: str
    title: str
    statement: str
    requirement_type: RequirementType
    nfr_category: str | None = None
    classification: Classification
    confirmation: Confirmation
    priority: str = TBC  # only ever a priority stated in the input; otherwise To Be Confirmed
    evidence: list[Evidence] = Field(default_factory=list)
    derived_from: list[str] = Field(default_factory=list)
    related_ids: list[str] = Field(default_factory=list)
    rationale: str | None = None


class Assumption(BaseModel):
    id: str
    statement: str
    origin: Literal["stated", "inferred"]
    confirmation: Confirmation
    evidence: list[Evidence] = Field(default_factory=list)
    related_ids: list[str] = Field(default_factory=list)
    rationale: str | None = None


class Dependency(BaseModel):
    id: str
    description: str
    origin: Literal["stated", "inferred"]
    confirmation: Confirmation
    evidence: list[Evidence] = Field(default_factory=list)
    related_ids: list[str] = Field(default_factory=list)
    rationale: str | None = None


class Ambiguity(BaseModel):
    id: str
    issue: str
    evidence: list[Evidence]
    question_id: str | None = None


class Conflict(BaseModel):
    id: str
    description: str
    item_ids: list[str]


class Gap(BaseModel):
    id: str
    area: str
    description: str
    basis: Literal["sop_policy", "analyst_suggestion"]
    policy_id: str | None = None
    policy_source: str | None = None


class ClarificationQuestion(BaseModel):
    id: str
    question: str
    reason: str
    priority: QuestionPriority
    related_ids: list[str] = Field(default_factory=list)


class AnsweredClarification(BaseModel):
    """A question answered in an earlier run; the answer is itself a project input."""

    question: str
    answer_input_id: str
    answered_by: str | None = None


class RejectedItem(BaseModel):
    kind: str
    text: str
    reason: str
    quote: str | None = None


class AnalysedInput(BaseModel):
    input_id: str
    file_name: str
    input_type: InputType
    sha256: str


class RequirementAnalysis(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    project_id: str
    generated_at: datetime = Field(default_factory=utc_now)
    model: str
    inputs: list[AnalysedInput]
    objectives: list[BusinessObjective] = Field(default_factory=list)
    stakeholders: list[Stakeholder] = Field(default_factory=list)
    processes: list[BusinessProcess] = Field(default_factory=list)
    requirements: list[Requirement] = Field(default_factory=list)
    assumptions: list[Assumption] = Field(default_factory=list)
    dependencies: list[Dependency] = Field(default_factory=list)
    ambiguities: list[Ambiguity] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    gaps: list[Gap] = Field(default_factory=list)
    questions: list[ClarificationQuestion] = Field(default_factory=list)
    answered: list[AnsweredClarification] = Field(default_factory=list)
    rejected: list[RejectedItem] = Field(default_factory=list)
    failed_sections: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def all_ids(self) -> set[str]:
        groups = (self.objectives, self.stakeholders, self.processes, self.requirements, self.assumptions,
                  self.dependencies, self.ambiguities, self.conflicts, self.gaps, self.questions)
        return {item.id for group in groups for item in group}

    def question(self, question_id: str) -> ClarificationQuestion | None:
        return next((q for q in self.questions if q.id == question_id), None)


# ---------------------------------------------------------------------------
# Pass A: per-section extraction (filled by the model)
# Optional values are empty strings, not nulls, to keep the schema simple.
# ---------------------------------------------------------------------------

_QUOTE = "Exact, contiguous, verbatim text copied from the document that states this item."


class XObjective(BaseModel):
    statement: str = Field(description="The business objective, as the text states it.")
    quote: str = Field(description=_QUOTE)


class XStakeholder(BaseModel):
    name_or_role: str = Field(description="Person, team, organisation or role named in the text.")
    description: str = Field(description="Their involvement or interest, as stated.")
    quote: str = Field(description=_QUOTE)


class XProcess(BaseModel):
    name: str = Field(description="Name of the business process.")
    description: str = Field(description="What the text says about it.")
    quote: str = Field(description=_QUOTE)


class XRequirement(BaseModel):
    title: str = Field(description="Short title.")
    statement: str = Field(description="The requirement restated without adding anything the text does not say.")
    requirement_type: RequirementType = Field(
        description="business: a business need or outcome; functional: system behaviour; "
                    "non_functional: a quality such as performance, security, availability; constraint: a fixed limit "
                    "such as budget, deadline, technology or regulation."
    )
    nfr_category: str = Field(description="For non_functional only: e.g. performance, security. Otherwise empty.")
    stated_priority: str = Field(description="Priority exactly as written in the text (e.g. 'must have'). Empty if none.")
    quote: str = Field(description=_QUOTE)


class XAssumption(BaseModel):
    statement: str = Field(description="An assumption the text itself states.")
    quote: str = Field(description=_QUOTE)


class XDependency(BaseModel):
    description: str = Field(description="A dependency the text itself states (system, team, data, approval, timing).")
    quote: str = Field(description=_QUOTE)


class XAmbiguity(BaseModel):
    issue: str = Field(description="Why this wording is vague, open to interpretation or incomplete.")
    quote: str = Field(description="The ambiguous wording, copied verbatim.")
    question: str = Field(description="A clear question to the business that would resolve it.")


class SectionExtraction(BaseModel):
    objectives: list[XObjective]
    stakeholders: list[XStakeholder]
    processes: list[XProcess]
    requirements: list[XRequirement]
    assumptions: list[XAssumption]
    dependencies: list[XDependency]
    ambiguities: list[XAmbiguity]


# ---------------------------------------------------------------------------
# Pass B: cross-document consolidation (filled by the model)
# ---------------------------------------------------------------------------

class XDuplicate(BaseModel):
    keep_id: str = Field(description="ID of the item to keep.")
    duplicate_ids: list[str] = Field(description="IDs of items of the same kind that say the same thing.")


class XConflict(BaseModel):
    description: str = Field(description="What contradicts what.")
    item_ids: list[str] = Field(description="Two or more IDs of the conflicting items.")


class XInferredRequirement(BaseModel):
    title: str
    statement: str
    requirement_type: RequirementType
    nfr_category: str = Field(description="For non_functional only. Otherwise empty.")
    derived_from: list[str] = Field(description="IDs of the explicit items this necessarily follows from.")
    rationale: str = Field(description="Why it follows from those items.")


class XProposedRequirement(BaseModel):
    title: str
    statement: str
    requirement_type: RequirementType
    nfr_category: str = Field(description="For non_functional only. Otherwise empty.")
    related_ids: list[str] = Field(description="IDs of related items, if any.")
    rationale: str = Field(description="Why the analyst suggests it. It is a proposal, not a business requirement.")


class XInferredAssumption(BaseModel):
    statement: str
    related_ids: list[str]
    rationale: str


class XInferredDependency(BaseModel):
    description: str
    related_ids: list[str]
    rationale: str


class XGap(BaseModel):
    area: str = Field(description="Topic that is missing or insufficiently covered.")
    description: str = Field(description="What is missing and why it matters for the SOW.")
    policy_id: str = Field(description="ID of the organisational policy item that requires it. Empty if none.")


class XQuestion(BaseModel):
    question: str
    reason: str
    priority: QuestionPriority = Field(
        description="blocking: the SOW cannot be scoped or estimated without it; important; nice_to_have."
    )
    related_ids: list[str]


class Consolidation(BaseModel):
    duplicates: list[XDuplicate]
    conflicts: list[XConflict]
    inferred_requirements: list[XInferredRequirement]
    proposed_requirements: list[XProposedRequirement]
    inferred_assumptions: list[XInferredAssumption]
    inferred_dependencies: list[XInferredDependency]
    gaps: list[XGap]
    questions: list[XQuestion]
