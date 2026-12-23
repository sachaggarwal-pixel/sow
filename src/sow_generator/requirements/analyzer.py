"""Two-pass requirement analysis with grounding and code-enforced classification.

Pass A (per input section): the model records what the text states; each item
is kept only if its verbatim quote is found in that section.
Pass B (all items): the model proposes duplicates, conflicts, inferred and
proposed items, gaps and questions; code validates every reference.
IDs are always assigned by code.
"""

import logging
import re
from collections import defaultdict
from dataclasses import dataclass

from ..grounding import escape_untrusted, locate_block, quote_problem, split_sections, wrap_document
from ..knowledge.models import DocumentBlock, PolicyItem
from ..knowledge.normalize import normalize_for_match
from ..knowledge.retrieval import NO_SOP_WARNING
from ..llm import StructuredLLM
from ..projects.models import Project, ProjectInput
from .models import (
    TBC,
    Ambiguity,
    AnalysedInput,
    AnsweredClarification,
    Assumption,
    BusinessObjective,
    BusinessProcess,
    ClarificationQuestion,
    Conflict,
    Consolidation,
    Dependency,
    Evidence,
    Gap,
    RejectedItem,
    Requirement,
    RequirementAnalysis,
    SectionExtraction,
    Stakeholder,
)
from .prompts import CONSOLIDATE_SYSTEM_PROMPT, EXTRACT_SYSTEM_PROMPT

logger = logging.getLogger(__name__)

PREFIXES = {
    "objective": "OBJ", "stakeholder": "STK", "process": "PRC", "requirement": "REQ", "assumption": "ASM",
    "dependency": "DEP", "ambiguity": "AMB", "conflict": "CNF", "gap": "GAP", "question": "CLQ",
}
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


class AnalysisTooLargeError(RuntimeError):
    pass


@dataclass
class ProjectSource:
    record: ProjectInput
    blocks: list[DocumentBlock]


class _Ids:
    def __init__(self) -> None:
        self._counts: dict[str, int] = defaultdict(int)

    def next(self, kind: str) -> str:
        self._counts[kind] += 1
        return f"{PREFIXES[kind]}-{self._counts[kind]:03d}"


def _key(text: str) -> str:
    return normalize_for_match(text)


class RequirementAnalyzer:
    def __init__(self, llm: StructuredLLM, model_name: str, *, max_section_chars: int,
                 consolidation_max_chars: int, sop_policies: list[PolicyItem], has_sop: bool):
        self._llm = llm
        self._model_name = model_name
        self._max_section_chars = max_section_chars
        self._max_consolidation_chars = consolidation_max_chars
        self._policies = {p.policy_id: p for p in sop_policies}
        self._has_sop = has_sop

    # ------------------------------------------------------------------ run

    def analyze(self, project: Project, sources: list[ProjectSource],
                answered: list[AnsweredClarification]) -> RequirementAnalysis:
        result = RequirementAnalysis(
            project_id=project.project_id, model=self._model_name, answered=answered,
            inputs=[AnalysedInput(input_id=s.record.input_id, file_name=s.record.file_name,
                                  input_type=s.record.input_type, sha256=s.record.sha256) for s in sources],
        )
        if not self._has_sop:
            result.warnings.append(NO_SOP_WARNING + " Gaps are analyst suggestions only.")
        ids = _Ids()
        self._input_numbers = set(_NUMBER.findall(" ".join(b.text for s in sources for b in s.blocks)))
        self._extract_all(sources, result, ids)
        self._consolidate(result, ids)
        return result

    # ------------------------------------------------------------- pass A

    def _extract_all(self, sources: list[ProjectSource], result: RequirementAnalysis, ids: _Ids) -> None:
        seen: dict[tuple[str, str], object] = {}

        def add(kind: str, text: str, evidence: Evidence, build):
            """Create an item, or merge evidence into an identical one already found."""
            existing = seen.get((kind, _key(text)))
            if existing is not None:
                existing.evidence.append(evidence)  # type: ignore[attr-defined]
                return None
            item = build(ids.next(kind))
            seen[(kind, _key(text))] = item
            return item

        for source in sources:
            rec = source.record
            for section in split_sections(source.blocks, self._max_section_chars):
                if not section.text.strip():
                    continue
                attributes = {"input": rec.input_id, "file": rec.file_name, "type": rec.input_type,
                              "section": section.label}
                if rec.input_type == "clarification_answer" and rec.answers_question:
                    attributes["answers_question"] = rec.answers_question
                prompt = wrap_document(section.text, **attributes) + "\n\nRecord what this text states."
                try:
                    extraction = self._llm.invoke(SectionExtraction, EXTRACT_SYSTEM_PROMPT, prompt)
                except Exception as exc:  # one section failing must not lose the run
                    logger.warning("requirement extraction failed for a section",
                                   extra={"input_id": rec.input_id, "section": section.label,
                                          "error": exc.__class__.__name__})
                    result.failed_sections.append(f"{rec.input_id} {section.label}: {exc.__class__.__name__}")
                    continue

                norm = normalize_for_match(section.text)

                def grounded(kind: str, text: str, quote: str) -> Evidence | None:
                    problem = quote_problem(quote, norm)
                    if problem:
                        result.rejected.append(RejectedItem(kind=kind, text=text, quote=quote, reason=problem))
                        return None
                    block = locate_block(quote, section)
                    return Evidence(input_id=rec.input_id, file_name=rec.file_name, input_type=rec.input_type,
                                    page=block.page, section_path=block.section_path, quote=quote.strip())

                for x in extraction.objectives:
                    if ev := grounded("objective", x.statement, x.quote):
                        if item := add("objective", x.statement, ev,
                                       lambda i, x=x, ev=ev: BusinessObjective(id=i, statement=x.statement, evidence=[ev])):
                            result.objectives.append(item)
                for x in extraction.stakeholders:
                    if ev := grounded("stakeholder", x.name_or_role, x.quote):
                        if item := add("stakeholder", x.name_or_role, ev,
                                       lambda i, x=x, ev=ev: Stakeholder(id=i, name_or_role=x.name_or_role,
                                                                         description=x.description, evidence=[ev])):
                            result.stakeholders.append(item)
                for x in extraction.processes:
                    if ev := grounded("process", x.name, x.quote):
                        if item := add("process", x.name, ev,
                                       lambda i, x=x, ev=ev: BusinessProcess(id=i, name=x.name,
                                                                             description=x.description, evidence=[ev])):
                            result.processes.append(item)
                for x in extraction.requirements:
                    if ev := grounded("requirement", x.statement, x.quote):
                        stated = x.stated_priority.strip()
                        priority = stated if stated and _key(stated) in norm else TBC
                        if item := add("requirement", x.statement, ev, lambda i, x=x, ev=ev, p=priority: Requirement(
                                id=i, title=x.title, statement=x.statement, requirement_type=x.requirement_type,
                                nfr_category=x.nfr_category or None, classification="explicit",
                                confirmation="stated_in_input", priority=p, evidence=[ev])):
                            result.requirements.append(item)
                for x in extraction.assumptions:
                    if ev := grounded("assumption", x.statement, x.quote):
                        if item := add("assumption", x.statement, ev, lambda i, x=x, ev=ev: Assumption(
                                id=i, statement=x.statement, origin="stated", confirmation="stated_in_input",
                                evidence=[ev])):
                            result.assumptions.append(item)
                for x in extraction.dependencies:
                    if ev := grounded("dependency", x.description, x.quote):
                        if item := add("dependency", x.description, ev, lambda i, x=x, ev=ev: Dependency(
                                id=i, description=x.description, origin="stated", confirmation="stated_in_input",
                                evidence=[ev])):
                            result.dependencies.append(item)
                for x in extraction.ambiguities:
                    if ev := grounded("ambiguity", x.issue, x.quote):
                        if item := add("ambiguity", x.quote, ev,
                                       lambda i, x=x, ev=ev: Ambiguity(id=i, issue=x.issue, evidence=[ev])):
                            result.ambiguities.append(item)
                            if x.question.strip():
                                question = self._add_question(result, ids, x.question, f"Ambiguity {item.id}: {x.issue}",
                                                              "important", [item.id])
                                item.question_id = question.id if question else None

    # ------------------------------------------------------------- pass B

    def _catalogue(self, result: RequirementAnalysis) -> str:
        def src(evidence: list[Evidence]) -> str:
            return "; ".join(e.label() for e in evidence[:3])

        lines = []
        for o in result.objectives:
            lines.append(f"[{o.id}] objective: {o.statement} | source: {src(o.evidence)}")
        for s in result.stakeholders:
            lines.append(f"[{s.id}] stakeholder: {s.name_or_role} - {s.description} | source: {src(s.evidence)}")
        for p in result.processes:
            lines.append(f"[{p.id}] process: {p.name} - {p.description} | source: {src(p.evidence)}")
        for r in result.requirements:
            nfr = f"/{r.nfr_category}" if r.nfr_category else ""
            lines.append(f"[{r.id}] requirement ({r.requirement_type}{nfr}, priority: {r.priority}): {r.title} - "
                         f"{r.statement} | source: {src(r.evidence)}")
        for a in result.assumptions:
            lines.append(f"[{a.id}] assumption: {a.statement} | source: {src(a.evidence)}")
        for d in result.dependencies:
            lines.append(f"[{d.id}] dependency: {d.description} | source: {src(d.evidence)}")
        for m in result.ambiguities:
            lines.append(f"[{m.id}] ambiguity: {m.issue} | source: {src(m.evidence)}")
        return "\n".join(lines)

    def _consolidation_prompt(self, result: RequirementAnalysis) -> str:
        sop = "\n".join(f"[{p.policy_id}] ({p.category}) {p.title}: {p.requirement}" for p in self._policies.values())
        answered = "\n".join(f"- {a.question}" for a in result.answered)
        existing = "\n".join(f"- {q.question}" for q in result.questions)
        return (
            "<extracted_items>\n" + escape_untrusted(self._catalogue(result)) + "\n</extracted_items>\n\n"
            "<sop_requirements>\n" + (escape_untrusted(sop) or "(none: no organisational policy available)")
            + "\n</sop_requirements>\n\n"
            "<answered_questions>\n" + (escape_untrusted(answered) or "(none)") + "\n</answered_questions>\n\n"
            "Questions already generated for ambiguities (do not repeat):\n" + (escape_untrusted(existing) or "(none)")
            + "\n\nConsolidate the analysis."
        )

    def _consolidate(self, result: RequirementAnalysis, ids: _Ids) -> None:
        if not result.all_ids():
            result.warnings.append("No items were extracted from the inputs; consolidation skipped.")
            return
        prompt = self._consolidation_prompt(result)
        if len(prompt) > self._max_consolidation_chars:
            raise AnalysisTooLargeError(
                f"The consolidation input is {len(prompt):,} characters, above the "
                f"{self._max_consolidation_chars:,} limit (SOW_CONSOLIDATION_MAX_CHARS). Nothing was truncated; "
                "split the project or raise the limit."
            )
        try:
            plan = self._llm.invoke(Consolidation, CONSOLIDATE_SYSTEM_PROMPT, prompt)
        except Exception as exc:
            logger.warning("consolidation failed", extra={"error": exc.__class__.__name__})
            result.failed_sections.append(f"consolidation: {exc.__class__.__name__}")
            result.warnings.append("Consolidation failed: duplicates, conflicts, inferred and proposed items, gaps "
                                   "and further questions were not produced. Re-run the analysis.")
            return
        self._apply(plan, result, ids)

    # -------------------------------------------------- validation of pass B

    def _apply(self, plan: Consolidation, result: RequirementAnalysis, ids: _Ids) -> None:
        groups = {"objective": result.objectives, "stakeholder": result.stakeholders, "process": result.processes,
                  "requirement": result.requirements, "assumption": result.assumptions,
                  "dependency": result.dependencies, "ambiguity": result.ambiguities}
        index = {item.id: (kind, item) for kind, items in groups.items() for item in items}
        remap: dict[str, str] = {}

        for dup in plan.duplicates:
            if dup.keep_id not in index:
                result.rejected.append(RejectedItem(kind="duplicate", text=dup.keep_id, reason="unknown keep_id"))
                continue
            kind, keep = index[dup.keep_id]
            for dup_id in dup.duplicate_ids:
                if dup_id == dup.keep_id or dup_id in remap:
                    continue
                if dup_id not in index or index[dup_id][0] != kind:
                    result.rejected.append(RejectedItem(kind="duplicate", text=dup_id,
                                                        reason="unknown ID or not the same kind as keep_id"))
                    continue
                keep.evidence.extend(index[dup_id][1].evidence)  # type: ignore[attr-defined]
                groups[kind][:] = [i for i in groups[kind] if i.id != dup_id]
                del index[dup_id]
                remap[dup_id] = dup.keep_id

        def refs(values: list[str]) -> list[str]:
            out: list[str] = []
            for value in values:
                target = remap.get(value, value)
                if target in index and target not in out:
                    out.append(target)
            return out

        def invents_number(*texts: str) -> bool:
            return any(n not in self._input_numbers for t in texts for n in _NUMBER.findall(t))

        for c in plan.conflicts:
            items = refs(c.item_ids)
            if len(items) < 2:
                result.rejected.append(RejectedItem(kind="conflict", text=c.description,
                                                    reason="fewer than two valid item IDs"))
                continue
            result.conflicts.append(Conflict(id=ids.next("conflict"), description=c.description, item_ids=items))

        for r in plan.inferred_requirements:
            basis = refs(r.derived_from)
            if not basis:
                result.rejected.append(RejectedItem(kind="inferred_requirement", text=r.statement,
                                                    reason="no valid explicit item in derived_from"))
            elif invents_number(r.title, r.statement):
                result.rejected.append(RejectedItem(kind="inferred_requirement", text=r.statement,
                                                    reason="introduces a numeric value not found in the inputs"))
            else:
                result.requirements.append(Requirement(
                    id=ids.next("requirement"), title=r.title, statement=r.statement,
                    requirement_type=r.requirement_type, nfr_category=r.nfr_category or None,
                    classification="inferred", confirmation="requires_business_confirmation",
                    derived_from=basis, rationale=r.rationale))

        for r in plan.proposed_requirements:
            if invents_number(r.title, r.statement):
                result.rejected.append(RejectedItem(kind="proposed_requirement", text=r.statement,
                                                    reason="introduces a numeric value not found in the inputs"))
                continue
            result.requirements.append(Requirement(
                id=ids.next("requirement"), title=r.title, statement=r.statement,
                requirement_type=r.requirement_type, nfr_category=r.nfr_category or None,
                classification="proposed", confirmation="requires_business_confirmation",
                related_ids=refs(r.related_ids), rationale=r.rationale))

        for a in plan.inferred_assumptions:
            if invents_number(a.statement):
                result.rejected.append(RejectedItem(kind="inferred_assumption", text=a.statement,
                                                    reason="introduces a numeric value not found in the inputs"))
                continue
            result.assumptions.append(Assumption(
                id=ids.next("assumption"), statement=a.statement, origin="inferred",
                confirmation="requires_business_confirmation", related_ids=refs(a.related_ids), rationale=a.rationale))

        for d in plan.inferred_dependencies:
            if invents_number(d.description):
                result.rejected.append(RejectedItem(kind="inferred_dependency", text=d.description,
                                                    reason="introduces a numeric value not found in the inputs"))
                continue
            result.dependencies.append(Dependency(
                id=ids.next("dependency"), description=d.description, origin="inferred",
                confirmation="requires_business_confirmation", related_ids=refs(d.related_ids), rationale=d.rationale))

        for g in plan.gaps:
            policy_id = g.policy_id.strip()
            if policy_id and policy_id not in self._policies:
                result.rejected.append(RejectedItem(kind="gap", text=g.description,
                                                    reason=f"policy_id '{policy_id}' is not in the knowledge base"))
                continue
            policy = self._policies.get(policy_id) if policy_id else None
            result.gaps.append(Gap(
                id=ids.next("gap"), area=g.area, description=g.description,
                basis="sop_policy" if policy else "analyst_suggestion",
                policy_id=policy.policy_id if policy else None,
                policy_source=policy.source.label() if policy else None))

        for q in plan.questions:
            self._add_question(result, ids, q.question, q.reason, q.priority, refs(q.related_ids))

        if remap:
            # Keep earlier links (ambiguity questions) pointing at surviving items.
            for question in result.questions:
                question.related_ids = refs(question.related_ids)

    def _add_question(self, result: RequirementAnalysis, ids: _Ids, text: str, reason: str, priority,
                      related: list[str]) -> ClarificationQuestion | None:
        key = _key(text)
        if not key:
            return None
        if any(_key(a.question) == key for a in result.answered):
            return None
        existing = next((q for q in result.questions if _key(q.question) == key), None)
        if existing:
            existing.related_ids += [r for r in related if r not in existing.related_ids]
            return existing
        question = ClarificationQuestion(id=ids.next("question"), question=text.strip(), reason=reason,
                                         priority=priority, related_ids=related)
        result.questions.append(question)
        return question
