# Enterprise SOW Generation System: Architecture

> Agent designs are in [agent.md](agent.md). Phase status is in [PROGRESS.md](PROGRESS.md).
> **Current state:** Phase 1 (SOP Knowledge Foundation) is approved. Phase 2 (Requirement Analysis) is implemented and awaiting approval. Phases 3–10 are not started.

## 1. Purpose

The system generates detailed, traceable Statements of Work that follow the organisation's own SOPs, SOW templates, estimation methods and governance rules, not generic templates. Inputs range from RFPs and BRDs to meeting notes and emails. Nine cooperating agents, orchestrated by LangGraph, turn those inputs into a reviewed DOCX.

## 2. Technology decisions

| Area | Decision | Status |
| --- | --- | --- |
| Language | Python 3.11+ (developed on 3.13.14) | Decided |
| LLM | Anthropic Claude through `langchain-anthropic`, default `claude-opus-5-5` | Decided |
| Structured LLM output | Claude's native JSON-schema output (`with_structured_output(method="json_schema")`). Forced tool calling is rejected by current Claude models. | Decided |
| Orchestration | LangGraph, supervisor pattern (Phase 8) | Decided |
| Embeddings | Local ONNX `all-MiniLM-L6-v2` (Chroma's built-in model): no key, and documents stay on the machine. Swappable behind `embeddings.py`. | Decided (Phase 1) |
| Vector store | Chroma (persistent, local) now; PostgreSQL + pgvector in Phase 10 | Decided |
| Structured knowledge | `sop_policy.json` (versioned schema) now; PostgreSQL in Phase 10 | Decided (Phase 1) |
| Document parsing | `pypdf` (PDF), `python-docx` (DOCX), standard library (TXT, MD, EML), `extract-msg` (Outlook MSG) | Decided |
| Project inputs | One isolated workspace per project under `data/projects/<project-id>/` | Decided (Phase 2) |
| Requirement IDs | Assigned by code: `OBJ` `STK` `PRC` `REQ` `ASM` `DEP` `AMB` `CNF` `GAP` `CLQ` + `-NNN`; inputs `IN-NNN` | Decided (Phase 2) |
| Interface | CLI (`sow`) now; FastAPI in Phase 10, using the same service classes | Decided |
| Observability | JSON logs and an audit log now; LangSmith, token and cost tracking later | Planned |

## 3. Target architecture

```
              ┌──────────────── CLI (now) / FastAPI (Phase 10) ────────────────┐
              │                                                                │
              ▼                                                                │
   LangGraph Supervisor (Phase 8) ── shared typed state ── checkpointer        │
      │                                                                        │
      ├─ SOP Knowledge Agent ◀── KnowledgeBase / KnowledgeRetriever (Phase 1) ─┘
      ├─ Requirement Analysis (Phase 2) ─ Validation ─ Human clarification
      ├─ Solution Architect ─ Functional Scope ─ NFR ─ Estimation
      ├─ SOW Writer ─ Quality Reviewer ─ (revise) ─ Human approval
      └─ DOCX generation (organisation template)

   Knowledge layer (Phase 1)
   ├── Structured: sop_policy.json  (policy items, each with a verbatim quote and source)
   ├── Unstructured: Chroma index    (chunks with document / page / section metadata)
   ├── Registry: registry.json       (documents, hashes, versions)
   └── Audit: audit.jsonl            (ingest, reject, extract, review, remove)

   Project layer (Phase 2)
   ├── project.json                  (inputs IN-001..., hashes, who provided them)
   ├── inputs/                       (isolated copies; clarification answers are inputs too)
   └── analysis/requirements_analysis.json + .md
```

## 4. Phase 1 knowledge pipeline

```
file ─▶ validate ─▶ isolated copy ─▶ load (PDF/DOCX) ─▶ normalise ─▶ chunk ─▶ embed ─▶ Chroma
         type by content,  data/knowledge/raw/   blocks with page   headers/footers  (section, page)
         size, ZIP bomb    <doc-id>.<ext>         + section path     removed

sow_template ─▶ headings ─▶ sow_section policy items (code, no LLM)
SOP-type docs ─▶ Claude extraction ─▶ quote must appear verbatim in source ─▶ accepted | rejected
policy items ─▶ human review (confirmed / rejected) ─▶ compliance checklist (code, no LLM)
```

## 4a. Phase 2 requirement analysis pipeline

```
project inputs ─▶ sections ─▶ Pass A (Claude, per section): stated items + verbatim quotes
                                 └─ code: quote found? ─▶ explicit item with evidence | rejected
               ─▶ Pass B (Claude, once): duplicates, conflicts, inferred, proposed, gaps, questions
                                 └─ code: IDs valid? basis exists? policy_id real? no invented numbers?
               ─▶ requirements_analysis.json + Markdown report
answer CLQ-nnn ─▶ new clarification_answer input (who, when) ─▶ next run cites it; question not re-asked
```

- **Classification is enforced in code.** Explicit items need a verified quote. Inferred items need at least one valid explicit basis in `derived_from`. Proposed items are always labelled as suggestions. Inferred and proposed items, and inferred assumptions and dependencies, are marked `requires_business_confirmation`.
- **No invented commitments.** A priority is kept only when its wording appears in the source; otherwise it is `To Be Confirmed`. An inferred or proposed item containing a number that appears in no input (for example "99.9%") is rejected.
- **Gap analysis.** It runs against the Phase 1 SOP policy items (`required_field`, `sow_section`). A gap that cites an unknown `policy_id` is rejected. Without an SOP, gaps are labelled analyst suggestions.
- **No silent truncation.** If the consolidation prompt exceeds `SOW_CONSOLIDATION_MAX_CHARS` (400,000), the run stops with a clear error.
- **Failure handling.** A failed section is recorded and the run continues. If consolidation fails, the extracted items are kept and a warning is recorded.

### Guarantees (both phases)

- **No fabricated policy.** A policy item exists only if its verbatim quote is found in the source section. Proposals that fail the check are stored as rejected extractions for review and are never used. Every item starts as `pending_confirmation`. With no SOP ingested, retrieval and the checklist warn instead of substituting generic content.
- **Traceability.** Every chunk and policy item carries its document ID, file name, document type, page (PDF) and section path.
- **Untrusted content isolation.** Document text is wrapped in escaped `<document>` tags, and the system prompt tells the model to treat it as data. Output is checked against a schema and then against the source text. Commands in documents are never executed.
- **Versioning.** Each document ID comes from its content hash. Re-ingesting identical content is a no-op. A new version with the same file name and type replaces the old one, along with its chunks, policies and raw copy. Review decisions survive re-extraction of unchanged items.
- **File safety.** Only `.pdf` and `.docx` are accepted, and the extension must match the content. The size limit is 25 MB, and DOCX files get a ZIP-bomb guard. Encrypted PDFs, legacy `.doc` files and scanned (text-less) PDFs are rejected with a clear message. Path containment is enforced for stored files.
- **Secrets.** `ANTHROPIC_API_KEY` is read from the environment or `.env` (gitignored) as a `SecretStr`, and is never logged.

## 5. Project structure

```
sow/
├── pyproject.toml              # package, pinned dependency ranges, `sow` command
├── .env.example                # variable names only
├── docs/                       # README.md (this), agent.md, PROGRESS.md
├── Dockerfile, .dockerignore   # CLI image (non-root, data in /data, no secrets baked in)
├── .github/workflows/ci.yml    # CI/CD: tests -> Docker image -> Amazon ECR
├── infra/aws/                  # AWS setup, Lightsail deploy script, ECR lifecycle policy
├── src/sow_generator/
│   ├── api/                    # FastAPI app (app.py) and HTTP Basic login (auth.py)
│   ├── config.py               # Settings (env prefix SOW_)
│   ├── logging_config.py       # JSON logging, AuditLog
│   ├── cli.py                  # `sow kb | project | analyze ...` commands
│   ├── llm.py                  # Claude structured-output client (shared)
│   ├── grounding.py            # sections, untrusted-text wrapping, quote checks (shared)
│   └── knowledge/
│       ├── models.py           # Pydantic models
│       ├── validation.py       # file and path validation
│       ├── loaders.py          # PDF/DOCX → blocks
│       ├── normalize.py        # text cleanup, quote-match form
│       ├── chunking.py         # (section, page) chunks
│       ├── embeddings.py       # embedding factory (local ONNX)
│       ├── vector_store.py     # Chroma index
│       ├── storage.py          # registry + policy store (atomic JSON)
│       ├── policy_extractor.py # Claude extraction + grounding; template structure
│       ├── retrieval.py        # hybrid structured + semantic retrieval
│       ├── checklist.py        # compliance checklist (JSON/Markdown)
│       └── service.py          # KnowledgeBase facade
│   ├── projects/               # Phase 2: project workspace and input registry
│   │   ├── models.py
│   │   └── workspace.py
│   └── requirements/           # Phase 2: Requirement Analysis Agent
│       ├── models.py           # records + Pass A/B schemas
│       ├── prompts.py
│       ├── analyzer.py         # two passes + code validation
│       ├── report.py           # Markdown report
│       └── service.py          # run / load / answer
├── tests/                      # 101 tests; fixtures generated at test time
└── data/                       # gitignored runtime data
```

## 6. Running

```powershell
cd sow
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
copy .env.example .env            # add ANTHROPIC_API_KEY to use extract-policy

.\.venv\Scripts\sow.exe kb ingest C:\path\to\sops --type sop
.\.venv\Scripts\sow.exe kb ingest C:\path\to\SOW-Template.docx --type sow_template
.\.venv\Scripts\sow.exe kb ingest C:\path\to\past-sows --type historical_sow
.\.venv\Scripts\sow.exe kb status
.\.venv\Scripts\sow.exe kb extract-policy
.\.venv\Scripts\sow.exe kb review APR-xxxxxxxxxx --status confirmed --reviewer "Jane Doe"
.\.venv\Scripts\sow.exe kb search "who approves the SOW" --type sop
.\.venv\Scripts\sow.exe kb checklist --format md --output out\checklist.md
.\.venv\Scripts\sow.exe kb remove doc-xxxxxxxxxxxxxxxx
```

Requirement analysis:

```powershell
.\.venv\Scripts\sow.exe project create acme-portal --name "ACME Supplier Portal"
.\.venv\Scripts\sow.exe project add-input acme-portal C:\path\to\BRD.docx --type brd --provided-by "Client PM"
.\.venv\Scripts\sow.exe project add-input acme-portal C:\path\to\emails --type email
.\.venv\Scripts\sow.exe analyze run acme-portal
.\.venv\Scripts\sow.exe analyze show acme-portal --output out\analysis.md
.\.venv\Scripts\sow.exe analyze answer acme-portal CLQ-002 "PDF and XML are both required." --by "Client PM"
.\.venv\Scripts\sow.exe analyze run acme-portal      # re-run with the answer included
```

Input types: `rfp`, `rfi`, `brd`, `frd`, `technical`, `meeting_notes`, `email`, `description`, `other`. Formats: PDF, DOCX, TXT, MD, EML, MSG.

Document types: `sop`, `sow_template`, `historical_sow`, `guideline`, `estimation_methodology`, `governance`.

Tests:

```powershell
.\.venv\Scripts\python.exe -m pytest -rs                    # offline suite
$env:SOW_RUN_MODEL_TESTS="1"; .\.venv\Scripts\python.exe -m pytest -rs   # + real local embedding model
# The live Claude tests (policy extraction, requirement analysis) run automatically when ANTHROPIC_API_KEY is set.
```

## 6a. CI/CD (GitHub Actions -> Amazon ECR)

**Decided (2026-12-23):** CI on GitHub Actions now; on `main`, build the CLI Docker image and push it to Amazon ECR in `ap-south-1`. Running the image on AWS (ECS Fargate, S3 or RDS storage) comes with the FastAPI server in Phase 10.

```
push / pull request ──> test (Python 3.11 + 3.13, pytest)
                          │
        pull request ─────┼──> docker-build (build only, no push)
                          │
        push to main ─────┴──> publish: OIDC sign-in ──> ECR login ──> build ──> push sow-generator:<commit-sha>
```

| Control | How |
| --- | --- |
| No AWS keys in GitHub | GitHub OIDC: short-lived tokens for IAM role `sow-github-ci` |
| Who can assume the role | Only `repo:sachaggarwal-pixel/sow:ref:refs/heads/main` (pull requests and other branches cannot) |
| What the role can do | Push and pull one ECR repository (`sow-generator`) and get an ECR login token; nothing else |
| Image tags | One immutable tag per commit SHA; never overwritten |
| Image security | Scan on push, AES-256 encryption, non-root user, `.env` and data excluded from the build |
| Image retention | Untagged images expire after 7 days; the newest 30 are kept |
| Supply chain | Every action pinned to a full commit SHA (version noted in a comment) |
| Secrets in CI | None. `ANTHROPIC_API_KEY` is not given to CI, so the live Claude tests are skipped there |

**One-time setup (you run these):**

1. Run `powershell -ExecutionPolicy Bypass -File infra\aws\setup.ps1`. It needs IAM and ECR permissions, is safe to re-run, and prints three values at the end.
2. On GitHub, open repo `sow` > Settings > Secrets and variables > Actions > **Variables**, and add `AWS_ROLE_ARN`, `AWS_REGION` (`ap-south-1`) and `ECR_REPOSITORY` (`sow-generator`) from the script's output.
3. Commit and push to `main`. Until `AWS_ROLE_ARN` is set, only the tests run and publish is skipped.

**Run the image** (from any machine logged in to ECR):

```powershell
docker run --rm -v sow-data:/data -e ANTHROPIC_API_KEY <registry>/sow-generator:<sha> kb status
```

**Status (2026-12-23): live.** AWS resources created, GitHub variables set, and the pipeline passes on `main` (tests on 3.11 and 3.13, image pushed to ECR and scanned).

**Notes and limitations:**

- The repo uses GitHub's *immutable* OIDC subject (`repo:<owner>@<id>/<repo>@<id>:ref:refs/heads/main`); `setup.ps1` reads this format from GitHub with the `gh` CLI.
- Images are pushed as a single manifest (`provenance: false`) so ECR scan-on-push works and the lifecycle rule cannot break an image index.
- The first scan found 2 critical and 5 high findings, all in Debian base-image packages (`perl`, `util-linux`), not in project code. Not yet fixed.
- ECR basic scanning covers OS packages only, not Python libraries (that needs Amazon Inspector enhanced scanning, which is paid).
- The local embedding model (79 MB) downloads on first use inside a container; it is not baked into the image.

## 6b. Web API on AWS Lightsail

**Decided (2026-12-23):** FastAPI with its interactive `/docs` page, one username and password, hosted on a Lightsail container service (`sow-agent`, power micro: 0.25 vCPU, 1 GB, $10/month) in `ap-south-1`. Deployed without a Claude key for now.

| Route | Purpose |
| --- | --- |
| `GET /health` | Public health check (`claude_configured` shows whether a key is set) |
| `GET/POST /api/kb/documents`, `DELETE /api/kb/documents/{id}` | List, upload (PDF/DOCX + `doc_type`) and remove knowledge-base documents |
| `GET /api/kb/search?q=` | Policy items and passages, with sources |
| `GET /api/kb/policies`, `POST /api/kb/policies/extract`, `POST /api/kb/policies/{id}/review` | Policy items, Claude extraction, reviewer confirmation (reviewer = logged-in user) |
| `GET /api/kb/checklist?format=json\|markdown` | SOP compliance checklist |
| `GET/POST /api/projects`, `GET /api/projects/{id}` | Projects |
| `POST /api/projects/{id}/inputs`, `DELETE .../inputs/{input_id}` | Upload project inputs (PDF, DOCX, TXT, MD, EML, MSG) |
| `POST/GET /api/projects/{id}/analysis` | Run (needs Claude key) and read the requirement analysis |
| `POST /api/projects/{id}/clarifications/{CLQ}/answer` | Record an answer as a traceable input |

**Security:** every route except `/health` (including `/docs`) needs the login. The server refuses to start without `SOW_WEB_USERNAME` and `SOW_WEB_PASSWORD_HASH`, and only a salted PBKDF2 hash is stored. Uploads are size-limited, file names are sanitised, and files go to an isolated temp folder that is deleted after processing. Requests that change data run one at a time, because the stores are single-writer.

**Deploy or redeploy:** `powershell -ExecutionPolicy Bypass -File infra\aws\deploy-lightsail.ps1` (deploys the image of the current commit and reads the login from `sow\.env`). It is run by hand, not by CI, because of the limitation below.

**Limitations:**

- **No persistent storage on Lightsail containers.** Each redeploy or restart starts with an empty knowledge base and no projects. This needs S3 sync or a move to ECS with EFS before real use.
- Analysis runs inside the request; a long Claude analysis may outlast HTTP timeouts. Background jobs are planned for Phase 10.
- A single shared login only, with no per-user accounts or roles.

## 7. Open questions

1. Organisational inputs: SOPs, the SOW template, historical approved SOWs, the estimation methodology and governance documents (none supplied yet).
2. Production database and hosting (Phase 10).
3. Who may confirm policy items, and should confirmation need a named role? (Phase 1 records the reviewer name only.)
4. Whether to enable Claude's server-side refusal fallback (needs a live key to verify through LangChain).
5. Large projects: the consolidation pass is one non-streaming call with up to 16,000 output tokens; very large projects may need streaming or splitting (to verify with a live key).

## 8. Change log

| Date | Change |
| --- | --- |
| 2026-12-21 | Research-assistant draft replaced by the SOW system architecture. Phase 1 implemented. |
| 2026-12-23 | Web API (FastAPI, login) and Lightsail deployment script; model baked into the image; image now serves the API by default. |
| 2026-12-23 | Fixes after the first demo run (test env isolation, embedding-model mismatch check, absolute index path). CI/CD added: GitHub Actions, Docker image, Amazon ECR via OIDC. |
| 2026-12-23 | Phase 2 implemented: project workspaces, TXT/MD/EML/MSG inputs, Requirement Analysis Agent, clarification answers. Shared `llm.py` and `grounding.py` extracted from Phase 1. |
