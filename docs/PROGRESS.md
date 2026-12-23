# Development Progress Tracker

| Phase | Name | Status | Approved | Notes |
| --- | --- | --- | --- | --- |
| 1 | SOP Knowledge Foundation | Implemented, tested | Approved 2026-12-21 | Live Claude extraction not yet run (no key) |
| 2 | Requirement Analysis | Implemented, tested | **Awaiting approval** | Full suite: 101 passed, 3 skipped (2 need a key, 1 opt-in model test) |
| 3 | Functional and NFR Agents | Not started | | |
| 4 | Solution Architect Agent | Not started | | |
| 5 | Estimation Engine | Not started | | |
| 6 | SOW Writer | Not started | | |
| 7 | Quality Reviewer | Not started | | |
| 8 | LangGraph Orchestration | Not started | | |
| 9 | Word Document Generation | Not started | | |
| 10 | Production Readiness | Not started | | CI/CD foundation added early (2026-12-23): tests + image to ECR; see README section 6a |

## Phase 1: detail

| Deliverable | Status | Evidence |
| --- | --- | --- |
| Project structure | Done | `pyproject.toml`, `src/sow_generator/` |
| PDF and DOCX ingestion | Done | `loaders.py`; `test_loaders.py` |
| Content extraction and normalisation | Done | `normalize.py`; header/footer removal test |
| SOP guideline parsing and policy extraction | Done; live run pending | `policy_extractor.py`; tested with a fake LLM only |
| Mandatory sections (from template) | Done | `template_section_items`; template ingest test |
| Structured SOP policy JSON | Done | `data/knowledge/sop_policy.json` (schema 1.0) |
| Chunking and metadata | Done | `chunking.py`; `test_chunking.py` |
| Vector indexing | Done | Chroma + local ONNX; real-model test passed |
| SOP retrieval | Done | `retrieval.py`; CLI `search` |
| Compliance checklist | Done | `checklist.py`; JSON and Markdown |
| Unit tests | Done | 56 tests |
| Documentation | Done | `docs/` |

## Phase 2: detail

| Deliverable | Status | Evidence |
| --- | --- | --- |
| Requirement extraction | Done; live run pending | `analyzer.py` Pass A; tested with a fake LLM |
| Requirement classification | Done | Explicit, inferred and proposed rules enforced in code |
| Functional and NFR identification | Done | `requirement_type`, `nfr_category` |
| Gap analysis | Done | Against SOP policy items, or analyst suggestions |
| Ambiguity detection | Done | `AMB-` items, each with a linked `CLQ-` question |
| Conflict detection | Done | `CNF-` items with at least two valid IDs |
| Clarification questions and answers | Done | `sow analyze answer`; the answer becomes a traceable input |
| Structured output | Done | `requirements_analysis.json` (schema 1.0) and `.md` |
| Project workspaces and inputs | Done | PDF, DOCX, TXT, MD, EML, MSG |
| Tests | Done | 45 new Phase 2 tests |

### Fixes after the first demo run (2026-12-23)

Found by running the CLI end to end on synthetic files; each has a regression test in `tests/test_isolation.py`.

| Issue | Fix |
| --- | --- |
| Tests read real `SOW_*` settings, so with `SOW_DATA_DIR` set they wrote test data into that folder | Autouse fixture in `tests/conftest.py` clears every `SOW_*` variable except `SOW_RUN_MODEL_TESTS` |
| Switching the embedding model on an existing index crashed with a raw Chroma dimension error, and an ingest could fail after removing a superseded version | `KnowledgeIndex.ensure_compatible()` checks vector size before any change and raises `IndexMismatchError`; the CLI prints a clear message (exit 2) |
| Chroma caches clients by the path string, so a relative data path was shared across working directories (intermittent "Error purging logs", 3 in 15 runs) | The index path is resolved to an absolute path (0 in 15 runs after the fix) |

Suite after the fixes: 101 passed, 3 skipped, in 5 consecutive runs.

### Inputs still missing

- Organisational SOPs, SOW template, historical approved SOWs, and estimation and governance documents
- `ANTHROPIC_API_KEY`, to run the live policy-extraction and requirement-analysis tests
- A real Outlook `.msg` sample (the MSG loader is tested with a stubbed parser only)

## CI/CD (added 2026-12-23, ahead of Phase 10)

| Item | Status | Evidence |
| --- | --- | --- |
| GitHub Actions workflow | Live | Run 51277719950: tests (3.11, 3.13) passed; image pushed |
| Docker image in ECR | Live | `sow-generator:<commit-sha>` in ap-south-1, single manifest, scanned |
| AWS setup (OIDC provider, role, ECR) | Done | `infra/aws/setup.ps1` run twice (second run skipped existing resources) |
| GitHub repository variables | Done | `AWS_ROLE_ARN`, `AWS_REGION`, `ECR_REPOSITORY` |
| Image vulnerabilities | Open | First scan: 2 critical, 5 high, 6 medium, all in Debian base packages (perl, util-linux) |

Issues found while going live, all fixed: PowerShell 5.1 stderr handling in `setup.ps1`; GitHub immutable OIDC subject format; provenance attestation index blocking ECR scans.

## Web API on Lightsail (added 2026-12-23, ahead of Phase 10)

| Item | Status | Evidence |
| --- | --- | --- |
| FastAPI app and login | Done | `tests/test_api.py`: 8 tests; local server smoke test with the real model |
| Lightsail deploy script | Written | `infra/aws/deploy-lightsail.ps1` |
| Persistent storage | Not done | Data is lost on each redeploy (known limitation) |
