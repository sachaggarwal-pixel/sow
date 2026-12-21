# Agents: Design and Agentic Work

> **Status:** Draft. Items marked **Proposed** or **Open** need your sign-off.
> For the overall system architecture, see [README.md](README.md).

## 1. Agent team

| Agent | Job | Input | Output | Status |
| --- | --- | --- | --- | --- |
| Planner | Breaks the question into focused sub-questions, each with 1 to 3 search queries | User question | Research plan | Proposed |
| Researcher (one per sub-question, run in parallel) | Searches the web and summarises what the results say, citing only real results | One sub-question | Finding with sources | Proposed |
| Writer | Writes a structured markdown report from the findings, with inline citations such as [1] | Question and all findings (plus review feedback when revising) | Draft report | Proposed |
| Reviewer | Checks the draft for unsupported claims, wrong citations and missing parts | Draft and findings | Approve, or a list of issues | Proposed |

## 2. Flow (LangGraph)

```
START ─▶ Planner ─▶ Researcher × N (parallel) ─▶ Writer ─▶ Reviewer ─┬─▶ Finalize ─▶ END
                                                    ▲                 │
                                                    └── not approved ─┘
                                                     (up to max revisions)
```

- **Fan-out:** the planner's sub-questions each go to their own researcher in parallel.
- **Revision loop:** the reviewer sends the draft back to the writer until it's approved or the revision cap is reached.
- **Finalize:** adds a numbered Sources list built from real search results. The model never writes that list.

## 3. LLM configuration (pluggable)

Each agent can use a different provider and model, set in `.env` as `provider:model`:

| Setting | Example | Notes |
| --- | --- | --- |
| `LLM_DEFAULT_MODEL` | `openai:gpt-4.1-mini` | Used by any agent without its own setting |
| `LLM_PLANNER_MODEL` | `anthropic:claude-opus-5-5` | Optional |
| `LLM_RESEARCHER_MODEL` | `google_genai:<gemini model>` | Optional |
| `LLM_WRITER_MODEL` | | Optional |
| `LLM_REVIEWER_MODEL` | | Optional |

Provider notes:
- **Claude (Opus 5.5 and later):** don't send `temperature`, and don't force a tool call. Use native structured output (JSON schema) rather than forced tool calling.
- **All providers:** set request timeouts and retries; read each response by field.

Model choice per agent: **Open**.

## 4. Structured outputs (proposed)

| Schema | Fields |
| --- | --- |
| ResearchPlan | sub_questions: list of { question, search_queries } |
| FindingDraft | summary, key_points, cited_results (result numbers) |
| Review | approved, issues |

Researchers cite search results by number, and the code maps those numbers to URLs, so a model can't invent a source.

## 5. Guardrails (proposed)

| Guardrail | Default |
| --- | --- |
| Maximum sub-questions | 5 |
| Maximum revisions | 2 |
| Maximum parallel researchers | 4 |
| LLM timeout and retries | 120 s, 3 retries |
| Invalid citation check | Automatic; the draft is rejected if it cites a source number that doesn't exist |
| Search failure | The researcher continues and records the error, so the whole run doesn't fail |
| Cancellation | Checked between steps |

## 6. Prompts

To be written and agreed one agent at a time: planner, researcher, writer, reviewer.

## 7. Testing and evaluation (proposed)

- Unit tests with a fake LLM and fake search, covering the happy path, the revision loop, the caps and search failures.
- Later, an evaluation set of real questions to compare models and prompts.

## 8. Work log

| Date | Step | Status |
| --- | --- | --- |
| 2026-12-21 | Agent team and flow drafted | Draft, awaiting your review |
| 2026-12-21 | Draft files `config.py`, `schemas.py` and `search.py` created in `research-assistant/backend/agents/` (before the ask-first rule) | Kept as is, pending your decision |
