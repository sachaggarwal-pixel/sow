"""SOP compliance checklist, built in code from the structured policy (no LLM).

Every check points at the policy item and source location it came from. If the
knowledge base holds no SOP, the checklist says so instead of inventing checks.
"""

from .models import POLICY_CATEGORIES, ChecklistItem, ComplianceChecklist, PolicyItem, SOPPolicy
from .retrieval import NO_SOP_WARNING
from .storage import DocumentRegistry

_CATEGORY_TITLES = {
    "sow_section": "SOW sections",
    "required_field": "Required fields",
    "approval_rule": "Approval rules",
    "document_policy": "Document policies",
    "estimation_policy": "Estimation policies",
    "governance_rule": "Governance rules",
}


def _check_text(item: PolicyItem) -> str:
    if item.category == "sow_section":
        return f"The SOW contains the section: {item.title}"
    if item.category == "required_field":
        return f"The SOW states the required field: {item.title}. {item.requirement}"
    return item.requirement


def build_checklist(policy: SOPPolicy, registry: DocumentRegistry) -> ComplianceChecklist:
    usable = [i for i in policy.items if i.review_status != "rejected"]
    order = {c: n for n, c in enumerate(POLICY_CATEGORIES)}
    usable.sort(key=lambda i: (order[i.category], i.source.document_id, i.source.page or 0))

    checklist = ComplianceChecklist(
        items=[
            ChecklistItem(
                check_id=f"CHK-{n:03d}",
                category=item.category,
                check=_check_text(item),
                obligation=item.obligation,
                policy_id=item.policy_id,
                review_status=item.review_status,
                source=item.source.label(),
            )
            for n, item in enumerate(usable, start=1)
        ],
        coverage={c: sum(1 for i in usable if i.category == c) for c in POLICY_CATEGORIES},
    )

    if not registry.has_type("sop"):
        checklist.warnings.append(NO_SOP_WARNING)
    if not registry.has_type("sow_template"):
        checklist.warnings.append("No organisational SOW template has been ingested; the section structure is unknown.")
    for category, count in checklist.coverage.items():
        if count == 0:
            checklist.warnings.append(
                f"No {_CATEGORY_TITLES[category].lower()} found in the ingested documents: To Be Confirmed with the organisation."
            )
    pending = sum(1 for i in usable if i.review_status == "pending_confirmation")
    if pending:
        checklist.warnings.append(f"{pending} check(s) come from policy items still pending reviewer confirmation.")
    return checklist


def render_markdown(checklist: ComplianceChecklist) -> str:
    lines = ["# SOP Compliance Checklist", "", f"Generated: {checklist.generated_at:%Y-%m-%d %H:%M UTC}", ""]
    if checklist.warnings:
        lines += ["## Warnings", ""] + [f"- {w}" for w in checklist.warnings] + [""]
    for category in POLICY_CATEGORIES:
        items = [i for i in checklist.items if i.category == category]
        if not items:
            continue
        lines += [f"## {_CATEGORY_TITLES[category]}", "",
                  "| ID | Check | Obligation | Status | Source | Policy |",
                  "|---|---|---|---|---|---|"]
        for i in items:
            check = i.check.replace("|", "\\|").replace("\n", " ")
            source = i.source.replace("|", "\\|")
            lines.append(f"| {i.check_id} | [ ] {check} | {i.obligation} | {i.review_status} | {source} | {i.policy_id} |")
        lines.append("")
    if not checklist.items:
        lines += ["_No checks: no organisational policy is available yet._", ""]
    return "\n".join(lines)
