"""Markdown rendering of a requirement analysis, for business review."""

from .models import Evidence, Requirement, RequirementAnalysis


def _cell(text: str | None) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ")


def _sources(evidence: list[Evidence]) -> str:
    return "<br>".join(_cell(e.label()) for e in evidence) or "-"


def _req_table(requirements: list[Requirement], basis_header: str, basis) -> list[str]:
    lines = [f"| ID | Type | Title | Statement | Priority | {basis_header} |", "|---|---|---|---|---|---|"]
    for r in requirements:
        kind = r.requirement_type + (f" ({r.nfr_category})" if r.nfr_category else "")
        lines.append(f"| {r.id} | {kind} | {_cell(r.title)} | {_cell(r.statement)} | {_cell(r.priority)} | {basis(r)} |")
    return lines


def render_markdown(a: RequirementAnalysis) -> str:
    explicit = [r for r in a.requirements if r.classification == "explicit"]
    inferred = [r for r in a.requirements if r.classification == "inferred"]
    proposed = [r for r in a.requirements if r.classification == "proposed"]
    out = [
        f"# Requirement Analysis: {a.project_id}", "",
        f"Generated {a.generated_at:%Y-%m-%d %H:%M UTC} with {a.model}.", "",
        "| Explicit | Inferred | Proposed | Assumptions | Dependencies | Ambiguities | Conflicts | Gaps | Open questions |",
        "|---|---|---|---|---|---|---|---|---|",
        f"| {len(explicit)} | {len(inferred)} | {len(proposed)} | {len(a.assumptions)} | {len(a.dependencies)} | "
        f"{len(a.ambiguities)} | {len(a.conflicts)} | {len(a.gaps)} | {len(a.questions)} |", "",
        "> Only **explicit** items are stated in the inputs. Inferred and proposed items, and inferred assumptions "
        "and dependencies, **require business confirmation** and are not approved requirements.", "",
    ]
    if a.warnings or a.failed_sections:
        out += ["## Warnings", ""] + [f"- {w}" for w in a.warnings]
        out += [f"- Failed: {f}" for f in a.failed_sections] + [""]

    out += ["## Inputs", "", "| ID | File | Type |", "|---|---|---|"]
    out += [f"| {i.input_id} | {_cell(i.file_name)} | {i.input_type} |" for i in a.inputs] + [""]

    out += ["## Business objectives", ""]
    out += [f"- **{o.id}** {o.statement}  \n  _Source: {_sources(o.evidence)}_" for o in a.objectives] or ["_None stated._"]
    out += ["", "## Stakeholders", ""]
    out += [f"- **{s.id}** {s.name_or_role}: {s.description}  \n  _Source: {_sources(s.evidence)}_"
            for s in a.stakeholders] or ["_None stated._"]
    out += ["", "## Business processes", ""]
    out += [f"- **{p.id}** {p.name}: {p.description}  \n  _Source: {_sources(p.evidence)}_"
            for p in a.processes] or ["_None stated._"]

    out += ["", "## Requirements", "", "### Explicit (stated in the inputs)", ""]
    out += _req_table(explicit, "Source", lambda r: _sources(r.evidence)) if explicit else ["_None._"]
    out += ["", "### Inferred (requires business confirmation)", ""]
    out += _req_table(inferred, "Derived from / rationale",
                      lambda r: _cell(", ".join(r.derived_from) + " - " + (r.rationale or ""))) if inferred else ["_None._"]
    out += ["", "### Proposed (analyst suggestions, require business confirmation)", ""]
    out += _req_table(proposed, "Rationale", lambda r: _cell(r.rationale)) if proposed else ["_None._"]

    out += ["", "## Assumptions", ""]
    for x in a.assumptions:
        basis = _sources(x.evidence) if x.origin == "stated" else f"inferred, requires business confirmation: {_cell(x.rationale)}"
        out.append(f"- **{x.id}** {x.statement}  \n  _{basis}_")
    if not a.assumptions:
        out.append("_None._")
    out += ["", "## Dependencies", ""]
    for x in a.dependencies:
        basis = _sources(x.evidence) if x.origin == "stated" else f"inferred, requires business confirmation: {_cell(x.rationale)}"
        out.append(f"- **{x.id}** {x.description}  \n  _{basis}_")
    if not a.dependencies:
        out.append("_None._")

    out += ["", "## Ambiguities", ""]
    out += [f"- **{m.id}** {m.issue} (\"{_cell(m.evidence[0].quote)}\", {_sources(m.evidence)})"
            + (f" → {m.question_id}" if m.question_id else "") for m in a.ambiguities] or ["_None._"]
    out += ["", "## Conflicts", ""]
    out += [f"- **{c.id}** {c.description} ({', '.join(c.item_ids)})" for c in a.conflicts] or ["_None._"]
    out += ["", "## Gaps", "", "| ID | Area | Description | Basis |", "|---|---|---|---|"]
    for g in a.gaps:
        basis = f"SOP policy {g.policy_id} ({_cell(g.policy_source)})" if g.basis == "sop_policy" else "Analyst suggestion"
        out.append(f"| {g.id} | {_cell(g.area)} | {_cell(g.description)} | {basis} |")
    out += ["", "## Clarification questions", "", "| ID | Priority | Question | Reason | Related |", "|---|---|---|---|---|"]
    for q in sorted(a.questions, key=lambda q: ("blocking", "important", "nice_to_have").index(q.priority)):
        out.append(f"| {q.id} | {q.priority} | {_cell(q.question)} | {_cell(q.reason)} | {', '.join(q.related_ids)} |")
    if a.answered:
        out += ["", "## Answered clarifications", ""]
        out += [f"- {_cell(x.question)} → answer in {x.answer_input_id}" + (f" (by {x.answered_by})" if x.answered_by else "")
                for x in a.answered]
    out += ["", f"_Rejected (ungrounded or invalid) model proposals: {len(a.rejected)}; see the JSON file._", ""]
    return "\n".join(out)
