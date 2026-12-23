# Agents: Design and Status

> Architecture: [README.md](README.md) · Progress: [PROGRESS.md](PROGRESS.md)

## 1. Agent roster

| # | Agent | Role (summary) | Phase | Status |
| --- | --- | --- | --- | --- |
| 1 | Supervisor | Routes the workflow, tracks state, triggers revisions and human approval | 8 | Not started |
| 2 | SOP Knowledge | Ingests SOPs, templates and past SOWs; extracts structured policy; retrieves guidance with sources | 1 | **Foundation built** (the LangGraph node comes in Phase 8) |
| 3 | Requirement Analysis | Extracts and classifies requirements (explicit / inferred / proposed / assumptions / clarifications) | 2 | **Built** (awaiting approval; the LangGraph node comes in Phase 8) |
| 4 | Solution Architect | High-level architecture traceable to requirements | 4 | Not started |
| 5 | Functional Scope | Detailed, testable FR catalogue with IDs and acceptance criteria | 3 | Not started |
| 6 | NFR | Measurable NFRs; unspecified values marked "To Be Confirmed" | 3 | Not started |
| 7 | Estimation | WBS and three-point estimates: (O + 4M + P) / 6 | 5 | Not started |
| 8 | SOW Writer | Consolidates approved content into the organisation's structure | 6 | Not started |
| 9 | Quality Reviewer | Severity-rated review (Critical / High / Medium / Low); sends work back | 7 | Not started |

## 2. Target workflow (Phase 8)

```
USER INPUT ─▶ SUPERVISOR ─▶ SOP KNOWLEDGE ─▶ REQUIREMENT ANALYSIS ─▶ VALIDATION ─┬─▶ HUMAN CLARIFICATION
                                                                                 ▼
          SOLUTION ARCHITECT ─▶ FUNCTIONAL SCOPE ─▶ NFR ─▶ ESTIMATION ─▶ SOW WRITER ─▶ QUALITY REVIEWER
                                                                                     │ issues ─▶ relevant agent
                                                                                     ▼
                                                                   HUMAN APPROVAL ─▶ FINAL SOW (DOCX)
```

Cross-cutting rules: shared typed state, per-node retries, a checkpointer, maximum iteration limits (no infinite loops), and human approval before scope and estimates are final.

## 3. SOP Knowledge Agent: the Phase 1 foundation

What later agents call:

| Capability | API | Notes |
| --- | --- | --- |
| Ingest documents | `KnowledgeBase.ingest_path(path, doc_type)` | PDF/DOCX, file or folder |
| Structured policy | `KnowledgeBase.policies.items(categories, statuses)` | Categories: `sow_section`, `required_field`, `approval_rule`, `document_policy`, `estimation_policy`, `governance_rule` |
| Hybrid retrieval | `KnowledgeRetriever.retrieve(query, doc_types, categories)` | Returns policies, passages and warnings |
| Precedent | `KnowledgeRetriever.examples(query)` | Historical SOW passages only |
| Compliance checklist | `KnowledgeBase.checklist()` | Built in code from policy, with sources |

### Policy extraction prompt (Claude)

- The system prompt (`policy_extractor.SYSTEM_PROMPT`) frames document text as untrusted data, forbids adding generic best practice, and requires verbatim quotes.
- Output schema: `ExtractionResult { items: [ {category, title, requirement, obligation, source_quote} ] }`.
- After the call: the quote must be at least 12 characters and appear verbatim (whitespace- and case-normalised) in the section text. Otherwise the item is rejected with a reason.
- A failure in one section (timeout, API error) is recorded and the other sections continue.
- `sow_template` headings become `sow_section` items in code, with obligation `unspecified`. The template shows that a section exists, not that it is mandatory.

### Human-in-the-loop

- Every extracted item starts as `pending_confirmation`.
- `sow kb review <policy_id> --status confirmed|rejected --reviewer NAME` is recorded in the audit log.
- Retrieval returns pending items with a warning. `include_unconfirmed=False` returns confirmed items only.

## 3a. Requirement Analysis Agent (Phase 2)

| Capability | API |
| --- | --- |
| Project workspace | `ProjectWorkspace.create / add_inputs / remove_input / load` |
| Run analysis | `RequirementService.run(project_id, llm, model_name)` → `RequirementAnalysis` |
| Record an answer | `RequirementService.answer(project_id, question_id, answer, answered_by)` |
| Load the latest analysis | `RequirementService.load(project_id)` |

### Pass A: per-section extraction (`EXTRACT_SYSTEM_PROMPT`, schema `SectionExtraction`)

- Records only what the section states: objectives, stakeholders, processes, requirements (business, functional, non-functional, constraint), stated assumptions and dependencies, and ambiguities with a question for each.
- Every item needs a verbatim quote, which code verifies. Identical items across inputs are merged, and their evidence is combined.
- For clarification answers, the answered question is passed as an escaped attribute on the `<document>` tag.

### Pass B: consolidation (`CONSOLIDATE_SYSTEM_PROMPT`, schema `Consolidation`)

- Input: the catalogue of Pass A items by ID, the SOP requirements (`required_field`, `sow_section`), and the questions already answered. All of it is escaped as data.
- Output: duplicates, conflicts, inferred requirements, proposed requirements, inferred assumptions and dependencies, gaps and questions.
- Code validation:

| Model proposal | Rule |
| --- | --- |
| Duplicate | Same kind as `keep_id`, both IDs real; evidence is merged and references are remapped |
| Conflict | At least two valid IDs |
| Inferred requirement | At least one valid explicit ID in `derived_from`; no new numbers |
| Proposed requirement | Labelled `proposed` / `requires_business_confirmation`; no new numbers |
| Gap | `policy_id` empty (analyst suggestion) or a real knowledge-base policy |
| Question | Deduplicated against existing and answered questions |

### Classification in the output

| Classification | Meaning | Confirmation |
| --- | --- | --- |
| explicit | Stated in an input; has evidence | `stated_in_input` |
| inferred | Follows from the explicit items listed | `requires_business_confirmation` |
| proposed | Analyst suggestion | `requires_business_confirmation` |

## 4. Guardrails (Phase 1)

| Guardrail | Value |
| --- | --- |
| Allowed file types | `.pdf`, `.docx` (checked by content) |
| Maximum file size | 25 MB (`SOW_MAX_FILE_MB`) |
| Maximum DOCX uncompressed size | 200 MB (`SOW_MAX_DOCX_UNCOMPRESSED_MB`) |
| Characters per extraction call | 12,000 (`SOW_EXTRACTION_SECTION_CHARS`) |
| LLM timeout and retries | 300 s, 2 retries |
| Minimum quote length | 12 characters |
| Project input types | `.pdf`, `.docx`, `.txt`, `.md`, `.eml`, `.msg` (checked by content; email attachments are flagged, not read) |
| Consolidation prompt limit | 400,000 characters (`SOW_CONSOLIDATION_MAX_CHARS`); stops rather than truncates |
| Invented numbers | Inferred and proposed items with numbers absent from the inputs are rejected |

## 5. Work log

| Date | Step | Status |
| --- | --- | --- |
| 2026-12-21 | Master instructions received; the research-assistant plan was superseded | Done |
| 2026-12-21 | Phase 1: SOP knowledge foundation | Approved |
| 2026-12-23 | Phase 2: requirement analysis | Implemented, awaiting approval |
