"""Run, load and answer requirement analyses for a project."""

from datetime import UTC, datetime

from ..config import Settings
from ..knowledge.storage import DocumentRegistry, PolicyStore, write_json_atomic
from ..llm import StructuredLLM
from ..logging_config import AuditLog
from ..projects.models import ProjectInput
from ..projects.workspace import ProjectError, ProjectWorkspace
from .analyzer import ProjectSource, RequirementAnalyzer
from .models import AnsweredClarification, RequirementAnalysis
from .report import render_markdown

ANALYSIS_JSON = "requirements_analysis.json"
ANALYSIS_MD = "requirements_analysis.md"
# SOP policy categories relevant to whether the inputs cover what a SOW needs.
GAP_POLICY_CATEGORIES = ["required_field", "sow_section"]


class RequirementService:
    def __init__(self, settings: Settings, workspace: ProjectWorkspace | None = None):
        self.settings = settings
        self.workspace = workspace or ProjectWorkspace(settings)
        self.audit = AuditLog(settings.audit_log_path)

    def run(self, project_id: str, llm: StructuredLLM, model_name: str) -> RequirementAnalysis:
        project = self.workspace.load(project_id)
        if not project.inputs:
            raise ProjectError(f"Project '{project_id}' has no inputs. Add some with: sow project add-input")

        policies = PolicyStore(self.settings.policy_path)
        registry = DocumentRegistry(self.settings.registry_path)
        analyzer = RequirementAnalyzer(
            llm, model_name,
            max_section_chars=self.settings.extraction_section_chars,
            consolidation_max_chars=self.settings.consolidation_max_chars,
            sop_policies=policies.items(categories=GAP_POLICY_CATEGORIES,
                                        statuses=["confirmed", "pending_confirmation"]),
            has_sop=registry.has_type("sop"),
        )
        sources = [ProjectSource(record=i, blocks=self.workspace.input_blocks(project_id, i))
                   for i in sorted(project.inputs, key=lambda i: i.input_id)]
        answered = [AnsweredClarification(question=i.answers_question or "", answer_input_id=i.input_id,
                                          answered_by=i.provided_by)
                    for i in project.inputs if i.input_type == "clarification_answer" and i.answers_question]

        analysis = analyzer.analyze(project, sources, answered)
        folder = self.workspace.analysis_dir(project_id)
        folder.mkdir(parents=True, exist_ok=True)
        write_json_atomic(folder / ANALYSIS_JSON, analysis)
        (folder / ANALYSIS_MD).write_text(render_markdown(analysis), encoding="utf-8")
        self.audit.record("requirements_analysed", project_id=project_id, model=model_name,
                          inputs=[i.input_id for i in analysis.inputs], requirements=len(analysis.requirements),
                          questions=len(analysis.questions), rejected=len(analysis.rejected),
                          failed_sections=len(analysis.failed_sections))
        return analysis

    def load(self, project_id: str) -> RequirementAnalysis:
        path = self.workspace.analysis_dir(project_id) / ANALYSIS_JSON
        if not path.exists():
            raise ProjectError(f"No analysis yet for '{project_id}'. Run: sow analyze run {project_id}")
        return RequirementAnalysis.model_validate_json(path.read_text(encoding="utf-8"))

    def answer(self, project_id: str, question_id: str, answer: str, answered_by: str) -> ProjectInput:
        """Record a business answer as a new, traceable project input for the next run."""
        if not answer.strip():
            raise ProjectError("The answer must not be empty.")
        analysis = self.load(project_id)
        question = analysis.question(question_id)
        if question is None:
            raise ProjectError(f"Question '{question_id}' is not in the latest analysis of '{project_id}'.")
        now = datetime.now(UTC)
        text = (f"# Answer to clarification question\n\n"
                f"Answered by {answered_by} on {now:%Y-%m-%d}.\n\n{answer.strip()}\n")
        record = self.workspace.add_generated_input(
            project_id, f"clarification-{question_id}-{now:%Y%m%d%H%M%S}.md", text,
            "clarification_answer", answered_by, answers_question=question.question)
        self.audit.record("clarification_answered", project_id=project_id, question_id=question_id,
                          input_id=record.input_id, answered_by=answered_by)
        return record
