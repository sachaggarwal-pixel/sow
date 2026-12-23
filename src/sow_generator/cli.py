"""Command-line interface.

    sow kb ingest PATH --type sop          Ingest a PDF/DOCX file or folder
    sow kb status                          List ingested documents and policy counts
    sow kb search "query" [--type sop]     Semantic search with source references
    sow kb extract-policy [--document ID]  Extract grounded policy items with Claude
    sow kb review POLICY_ID --status confirmed --reviewer NAME
    sow kb checklist [--format md|json] [--output FILE]
    sow kb remove DOCUMENT_ID

    sow project create PROJECT_ID --name NAME
    sow project list | show PROJECT_ID
    sow project add-input PROJECT_ID PATH... --type rfp|brd|... [--provided-by NAME]
    sow project remove-input PROJECT_ID INPUT_ID
    sow analyze run PROJECT_ID              Requirement analysis with Claude
    sow analyze show PROJECT_ID [--format md|json] [--output FILE]
    sow analyze answer PROJECT_ID CLQ-001 "answer" [--by NAME]
"""

import argparse
import getpass
import sys
from pathlib import Path

from .config import Settings
from .knowledge.checklist import render_markdown
from .knowledge.models import DOCUMENT_TYPES, POLICY_CATEGORIES
from . import llm as llm_module
from .knowledge.policy_extractor import ClaudePolicyLLM
from .knowledge.service import KnowledgeBase
from .knowledge.vector_store import IndexMismatchError
from .llm import MissingCredentialsError
from .logging_config import setup_logging
from .projects.models import UPLOADABLE_INPUT_TYPES
from .projects.workspace import ProjectError, ProjectWorkspace
from .requirements.analyzer import AnalysisTooLargeError
from .requirements.report import render_markdown as render_analysis
from .requirements.service import RequirementService

EXIT_OK, EXIT_FAILURE, EXIT_USAGE = 0, 1, 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sow", description="SOW generation system")
    groups = parser.add_subparsers(dest="group", required=True)
    kb = groups.add_parser("kb", help="SOP knowledge base").add_subparsers(dest="command", required=True)

    p = kb.add_parser("ingest", help="Ingest a PDF/DOCX file or a folder of them")
    p.add_argument("paths", nargs="+", type=Path)
    p.add_argument("--type", dest="doc_type", required=True, choices=DOCUMENT_TYPES)

    kb.add_parser("status", help="Show ingested documents and policy counts")

    p = kb.add_parser("search", help="Search the knowledge base")
    p.add_argument("query")
    p.add_argument("--type", dest="doc_types", action="append", choices=DOCUMENT_TYPES)
    p.add_argument("--category", dest="categories", action="append", choices=POLICY_CATEGORIES)
    p.add_argument("-k", type=int, default=5)
    p.add_argument("--json", action="store_true", help="Print JSON instead of text")

    p = kb.add_parser("extract-policy", help="Extract policy items with Claude (needs ANTHROPIC_API_KEY)")
    p.add_argument("--document", dest="document_ids", action="append")

    p = kb.add_parser("review", help="Confirm or reject an extracted policy item")
    p.add_argument("policy_id")
    p.add_argument("--status", required=True, choices=["confirmed", "rejected", "pending_confirmation"])
    p.add_argument("--reviewer", default=None, help="Defaults to the current OS user")

    p = kb.add_parser("checklist", help="Generate the SOP compliance checklist")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--output", type=Path)

    p = kb.add_parser("remove", help="Remove a document and everything derived from it")
    p.add_argument("document_id")

    project = groups.add_parser("project", help="Project workspaces and inputs").add_subparsers(
        dest="command", required=True)
    p = project.add_parser("create", help="Create a project workspace")
    p.add_argument("project_id", help="3-64 lowercase letters, digits and hyphens")
    p.add_argument("--name", required=True)
    project.add_parser("list", help="List projects")
    p = project.add_parser("show", help="Show a project's inputs")
    p.add_argument("project_id")
    p = project.add_parser("add-input", help="Add input documents (pdf, docx, txt, md, eml, msg)")
    p.add_argument("project_id")
    p.add_argument("paths", nargs="+", type=Path)
    p.add_argument("--type", dest="input_type", required=True, choices=UPLOADABLE_INPUT_TYPES)
    p.add_argument("--provided-by", default=None)
    p = project.add_parser("remove-input", help="Remove an input")
    p.add_argument("project_id")
    p.add_argument("input_id")

    analyze = groups.add_parser("analyze", help="Requirement analysis").add_subparsers(dest="command", required=True)
    p = analyze.add_parser("run", help="Analyse a project's inputs with Claude (needs ANTHROPIC_API_KEY)")
    p.add_argument("project_id")
    p = analyze.add_parser("show", help="Show the latest analysis")
    p.add_argument("project_id")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--output", type=Path)
    p = analyze.add_parser("answer", help="Record a business answer to a clarification question")
    p.add_argument("project_id")
    p.add_argument("question_id")
    p.add_argument("answer")
    p.add_argument("--by", dest="answered_by", default=None, help="Defaults to the current OS user")
    web = groups.add_parser("web", help="HTTP API server").add_subparsers(dest="command", required=True)
    p = web.add_parser("serve", help="Run the API (needs SOW_WEB_USERNAME and SOW_WEB_PASSWORD_HASH)")
    p.add_argument("--host", default="127.0.0.1", help="Use 0.0.0.0 inside a container")
    p.add_argument("--port", type=int, default=8000)
    p = web.add_parser("hash-password", help="Print a password hash for SOW_WEB_PASSWORD_HASH")
    p.add_argument("--generate", action="store_true",
                   help="Generate a random password, print it once with its hash")
    return parser


def _web(settings: Settings, args) -> int:
    from .api.auth import hash_password

    if args.command == "hash-password":
        if args.generate:
            import secrets
            password = secrets.token_urlsafe(18)
            _out(f"Password (shown once, store it safely): {password}")
        else:
            password = getpass.getpass("New password (12+ characters): ")
            if password != getpass.getpass("Repeat: "):
                _out("ERROR: passwords do not match")
                return EXIT_USAGE
        try:
            _out(f"SOW_WEB_PASSWORD_HASH={hash_password(password)}")
        except ValueError as exc:
            _out(f"ERROR: {exc}")
            return EXIT_USAGE
        return EXIT_OK
    if args.command == "serve":
        import uvicorn
        from .api.app import create_app

        try:
            app = create_app(settings)
        except RuntimeError as exc:
            _out(f"ERROR: {exc}")
            return EXIT_USAGE
        # One worker: the JSON and Chroma stores are single-writer.
        uvicorn.run(app, host=args.host, port=args.port, workers=1, proxy_headers=True,
                    forwarded_allow_ips="*", log_level=settings.log_level.lower())
        return EXIT_OK
    return EXIT_USAGE


def _out(text: str) -> None:
    sys.stdout.write(text + "\n")


def _ingest(kb: KnowledgeBase, args) -> int:
    failed = 0
    for path in args.paths:
        for r in kb.ingest_path(path, args.doc_type):
            if r.status == "failed":
                failed += 1
                _out(f"FAILED     {r.file_name}: {r.error}")
                continue
            line = f"{r.status.upper():<10} {r.file_name} -> {r.document_id} ({r.chunk_count} chunks)"
            if r.template_sections:
                line += f", {r.template_sections} template sections"
            if r.superseded:
                line += f", replaced {', '.join(r.superseded)}"
            _out(line)
            for warning in r.warnings:
                _out(f"           warning: {warning}")
    return EXIT_FAILURE if failed else EXIT_OK


def _status(kb: KnowledgeBase) -> int:
    records = kb.registry.all()
    if not records:
        _out("No documents ingested. Use: sow kb ingest PATH --type sop")
    for r in records:
        pages = f"{r.page_count} pages, " if r.page_count else ""
        _out(f"{r.document_id}  {r.doc_type:<22} {r.file_name}  ({pages}{r.chunk_count} chunks)")
    items = kb.policies.policy.items
    by_status = {s: sum(1 for i in items if i.review_status == s) for s in ("confirmed", "pending_confirmation", "rejected")}
    _out(f"\nPolicy items: {len(items)} (confirmed {by_status['confirmed']}, pending {by_status['pending_confirmation']}, "
         f"rejected {by_status['rejected']}); rejected extractions kept for review: {len(kb.policies.policy.rejected)}")
    return EXIT_OK


def _search(kb: KnowledgeBase, args) -> int:
    ctx = kb.retriever.retrieve(args.query, k=args.k, doc_types=args.doc_types, categories=args.categories)
    if args.json:
        _out(ctx.model_dump_json(indent=2))
        return EXIT_OK
    for warning in ctx.warnings:
        _out(f"warning: {warning}")
    if ctx.policies:
        _out("\nPolicy items:")
        for p in ctx.policies:
            _out(f"  [{p.policy_id}] ({p.category}, {p.obligation}, {p.review_status}) {p.title}\n"
                 f"      \"{p.source_quote}\"  - {p.source.label()}")
    _out("\nPassages:" if ctx.passages else "\nNo matching passages.")
    for hit in ctx.passages:
        snippet = hit.text.replace("\n", " ")
        _out(f"  {hit.score:.3f}  {hit.source.label()}\n      {snippet[:300]}")
    return EXIT_OK


def _extract(kb: KnowledgeBase, args) -> int:
    try:
        llm = ClaudePolicyLLM(kb.settings)
    except MissingCredentialsError as exc:
        _out(f"ERROR: {exc}")
        return EXIT_USAGE
    reports = kb.extract_policies(llm, args.document_ids)
    if not reports:
        _out("No SOP-type documents to extract from. Ingest with --type sop|guideline|estimation_methodology|governance.")
    for rep in reports:
        _out(f"{rep.document_id}: {len(rep.accepted)} accepted, {len(rep.rejected)} rejected (ungrounded), "
             f"{len(rep.failed_sections)} failed sections of {rep.sections_processed}")
        for failure in rep.failed_sections:
            _out(f"    failed: {failure}")
    return EXIT_FAILURE if any(r.failed_sections for r in reports) else EXIT_OK


def _checklist(kb: KnowledgeBase, args) -> int:
    checklist = kb.checklist()
    text = checklist.model_dump_json(indent=2) if args.format == "json" else render_markdown(checklist)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        _out(f"Checklist written to {args.output} ({len(checklist.items)} checks, {len(checklist.warnings)} warnings)")
    else:
        _out(text)
    return EXIT_OK


def _project(ws: ProjectWorkspace, args) -> int:
    if args.command == "create":
        p = ws.create(args.project_id, args.name)
        _out(f"Created project {p.project_id} ({p.name})")
        return EXIT_OK
    if args.command == "list":
        projects = ws.list_projects()
        if not projects:
            _out("No projects. Use: sow project create PROJECT_ID --name NAME")
        for p in projects:
            _out(f"{p.project_id:<30} {len(p.inputs):>3} inputs  {p.name}")
        return EXIT_OK
    if args.command == "show":
        p = ws.load(args.project_id)
        _out(f"{p.project_id}: {p.name}")
        for i in p.inputs:
            by = f", by {i.provided_by}" if i.provided_by else ""
            _out(f"  {i.input_id}  {i.input_type:<20} {i.file_name}{by}")
            for w in i.warnings:
                _out(f"           warning: {w}")
        return EXIT_OK
    if args.command == "add-input":
        failed = 0
        for path in args.paths:
            for r in ws.add_inputs(args.project_id, path, args.input_type, args.provided_by):
                if r.status == "failed":
                    failed += 1
                    _out(f"FAILED     {r.file_name}: {r.error}")
                else:
                    _out(f"{r.status.upper():<10} {r.file_name} -> {r.input_id}")
                    for w in r.warnings or []:
                        _out(f"           warning: {w}")
        return EXIT_FAILURE if failed else EXIT_OK
    if args.command == "remove-input":
        record = ws.remove_input(args.project_id, args.input_id)
        _out(f"Removed {record.input_id} ({record.file_name})")
        return EXIT_OK
    return EXIT_USAGE


def build_llm(settings: Settings):
    """Separate function so tests can substitute a fake model."""
    return llm_module.ClaudeStructuredLLM(settings)


def _analyze(service: RequirementService, args) -> int:
    if args.command == "run":
        try:
            llm = build_llm(service.settings)
        except MissingCredentialsError as exc:
            _out(f"ERROR: {exc}")
            return EXIT_USAGE
        a = service.run(args.project_id, llm, service.settings.llm_model)
        counts = {c: sum(1 for r in a.requirements if r.classification == c) for c in ("explicit", "inferred", "proposed")}
        _out(f"Analysed {len(a.inputs)} inputs: requirements {counts['explicit']} explicit, {counts['inferred']} inferred, "
             f"{counts['proposed']} proposed; {len(a.ambiguities)} ambiguities, {len(a.conflicts)} conflicts, "
             f"{len(a.gaps)} gaps, {len(a.questions)} questions; {len(a.rejected)} rejected proposals.")
        for w in a.warnings:
            _out(f"warning: {w}")
        for f in a.failed_sections:
            _out(f"failed: {f}")
        _out(f"Report: sow analyze show {args.project_id}")
        return EXIT_FAILURE if a.failed_sections else EXIT_OK
    if args.command == "show":
        a = service.load(args.project_id)
        text = a.model_dump_json(indent=2) if args.format == "json" else render_analysis(a)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text, encoding="utf-8")
            _out(f"Written to {args.output}")
        else:
            _out(text)
        return EXIT_OK
    if args.command == "answer":
        record = service.answer(args.project_id, args.question_id, args.answer, args.answered_by or getpass.getuser())
        _out(f"Recorded answer to {args.question_id} as input {record.input_id}. Re-run: sow analyze run {args.project_id}")
        return EXIT_OK
    return EXIT_USAGE


def _kb(kb: KnowledgeBase, args) -> int:
    if args.command == "ingest":
        return _ingest(kb, args)
    if args.command == "status":
        return _status(kb)
    if args.command == "search":
        return _search(kb, args)
    if args.command == "extract-policy":
        return _extract(kb, args)
    if args.command == "review":
        kb.review_policy(args.policy_id, args.status, args.reviewer or getpass.getuser())
        _out(f"{args.policy_id} -> {args.status}")
        return EXIT_OK
    if args.command == "checklist":
        return _checklist(kb, args)
    if args.command == "remove":
        record = kb.remove(args.document_id)
        _out(f"Removed {record.document_id} ({record.file_name})")
        return EXIT_OK
    return EXIT_USAGE


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = Settings()
    setup_logging(settings.log_level)
    try:
        if args.group == "kb":
            return _kb(KnowledgeBase(settings), args)
        if args.group == "project":
            return _project(ProjectWorkspace(settings), args)
        if args.group == "web":
            return _web(settings, args)
        if args.group == "analyze":
            return _analyze(RequirementService(settings), args)
    except KeyError as exc:
        _out(f"ERROR: not found: {exc.args[0]}")
        return EXIT_USAGE
    except (ProjectError, AnalysisTooLargeError, IndexMismatchError) as exc:
        _out(f"ERROR: {exc}")
        return EXIT_USAGE
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
