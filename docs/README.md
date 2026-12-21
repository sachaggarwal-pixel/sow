# Multi-Agent Research Assistant: Architecture

> **Status:** Draft. Items marked **Decided** are agreed. Items marked **Proposed** or **Open** still need your sign-off.
> Agent design (roles, prompts, flow and guardrails) lives in [agent.md](agent.md).

## 1. Purpose

A production-grade application that takes a research question and returns a cited report. Several AI agents work on it in turn: one plans the research, others carry it out, one writes the report and one reviews it.

## 2. Decisions so far

| Area | Choice | Status |
| --- | --- | --- |
| Use case | Research and report assistant | Decided |
| Agent orchestration | LangGraph | Decided |
| Backend API | Django | Decided |
| Frontend | React | Decided |
| LLM provider | Pluggable per agent (OpenAI, Google Gemini or Anthropic Claude, through LangChain chat models) | Decided |
| Way of working | You give each command; the assistant asks before acting | Decided |

## 3. High-level architecture (proposed)

```
 React UI ──HTTP/JSON──▶ Django API ──▶ Database (runs, events, reports)
    ▲                        │                    ▲
    └──── progress stream ───┘                    │
                                      Worker process (runs the LangGraph graph)
                                                  │
                         ┌────────────┬───────────┼────────────┐
                         ▼            ▼           ▼            ▼
                      Planner    Researchers    Writer      Reviewer
                                      │
                                Web search API
                                      │
                         LLM providers (OpenAI / Gemini / Claude)
```

| Layer | Responsibility | Status |
| --- | --- | --- |
| React UI | Submit questions, show live progress, display the final report with sources | Proposed |
| Django API | Validate requests, create and list runs, stream progress, handle cancellation and authentication | Proposed |
| Worker | Pick up queued runs and execute the agent graph outside the web request, so long runs don't time out | Proposed |
| Agent core | A LangGraph graph of planner, researcher, writer and reviewer agents, independent of Django so it can be tested on its own | Proposed |
| Database | Store runs, progress events, reports, sources and token usage | Open: SQLite for development, Postgres for production? |
| Web search | Supplies sources to the researcher agents | Open: which provider (for example Tavily)? |

## 4. Request lifecycle (proposed)

1. The user submits a question; the API stores a run with status `queued`.
2. A worker claims the run and sets it to `running`.
3. The graph runs: plan, then research in parallel, then write, then review (with up to N revisions).
4. Each step records a progress event, which the UI shows live.
5. The run ends as `succeeded`, `failed` or `cancelled`, and the report and sources are saved.

## 5. Non-functional requirements (proposed)

- **Reliability:** LLM timeouts and retries, a cap on revisions, recovery of runs whose worker died.
- **Cost control:** caps on sub-questions, concurrency and active runs; token usage recorded per run.
- **Security:** API key authentication in production, no secrets in the repository (`.env`), input validation.
- **Observability:** structured logs, a per-run event history, token usage per model.
- **Testability:** the agent core tested with fake LLMs and fake search; API and worker tests.

## 6. Project structure (proposed)

```
research-assistant/
├── backend/
│   ├── config/      # Django settings and URLs
│   ├── agents/      # LangGraph agent core (no Django imports)
│   ├── research/    # Django app: models, API views, worker
│   └── tests/
├── frontend/        # React app
└── .env.example
```

## 7. Open questions

1. Which web search provider should we use?
2. Which database for production, and where will it be hosted?
3. Which default model for each agent?
4. How should we run the background worker: our own worker process, Celery + Redis, or something else?
5. Who signs in, and how: an API key only, or user accounts?
6. Where will we deploy (for example Render, Vercel, AWS or Azure)?

## 8. Change log

| Date | Change |
| --- | --- |
| 2026-12-21 | First draft from the initial decisions |
