"""Command line: qc demo | process | retry | status | ask | eval | dev | serve | reset"""

from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path
from typing import Annotated, TextIO

import typer

from quote_comparator import application as svc
from quote_comparator import observability
from quote_comparator.bootstrap import get_container
from quote_comparator.domain.models import ClientRequirements, Submission, SubmissionStatus

cli = typer.Typer(help="Insurance Quote Comparator", no_args_is_help=True, add_completion=False)


def _print_submission(s: Submission) -> None:
    typer.echo(f"\n{s.building_name}  [{s.submission_id}]  status={s.status.value}")
    if s.error:
        typer.echo(f"  ERROR: {s.error}")
    for f in s.flags:
        mark = "open" if f.open else "resolved"
        typer.echo(f"  - {f.severity.value.upper():8} {f.code:18} {f.insurer or '':32} ({mark}) {f.message[:90]}")
    for g in s.pending_groups():
        typer.echo(f"  ? match pending: {g.canonical_name}  <=  {' / '.join(g.members)}")
    if s.recommendation:
        typer.echo(f"  Recommended (AI draft): {s.recommendation.recommended_insurer}")
    for kind, path in s.outputs.items():
        typer.echo(f"  {kind}: {path}")


def _auto_review(s: Submission, resolve_critical: bool) -> Submission:
    c = get_container()
    flags = {f.flag_id: "Demo: acknowledged by reviewer" for f in s.open_critical_flags()} if resolve_critical else {}
    return svc.submit_review(
        c,
        s.submission_id,
        groups={g.group_id: True for g in s.pending_groups()},
        flags=flags,
        actor="demo.reviewer",
        role="reviewer",
    )


def ensure_utf8_output(*streams: TextIO) -> None:
    """Write UTF-8 even when Windows gives Python a legacy code page (cp1252) for a pipe or a redirected file.

    Quote text can contain any character (Arabic names, ✓ / ✗ / ⚠); without this, `qc status > out.txt` crashes
    with UnicodeEncodeError on Windows.
    """
    for stream in streams:
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if encoding != "utf8" and isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


@cli.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False) -> None:
    ensure_utf8_output(sys.stdout, sys.stderr)
    observability.configure_logging("INFO" if verbose else "WARNING")


@cli.command()
def demo(
    auto_review: Annotated[bool, typer.Option(help="Confirm matches and acknowledge flags automatically")] = True,
) -> None:
    """Process the 4 bundled demo buildings (16 synthetic quotes)."""
    c = get_container()
    for building, files in svc.demo_files().items():
        sub, stored = svc.create_submission(
            c,
            client_name=svc.DEMO_CLIENT,
            building_name=building,
            requirements=svc.DEMO_REQUIREMENTS.get(building, ClientRequirements()),
            files=files,
            actor="cli",
        )
        sub = svc.process(c, sub.submission_id, stored)
        if auto_review and sub.status == SubmissionStatus.NEEDS_REVIEW:
            sub = _auto_review(sub, resolve_critical=True)
        _print_submission(sub)
    p = svc.client_portfolio(c, svc.DEMO_CLIENT)
    typer.echo("\nClient portfolio (total calculated gross premium per insurer):")
    for e in p.insurers:
        typer.echo(
            f"  {e.insurer:32} buildings quoted {len(e.buildings_quoted)}/{len(p.buildings)}  "
            f"total {'/'.join(e.currencies) or '-'} {e.total_gross_premium:,.0f}"
        )


@cli.command()
def process(
    files: Annotated[list[Path], typer.Argument(exists=True, dir_okay=False, help="2-6 quotation PDFs")],
    client: Annotated[str, typer.Option(help="Client name")],
    building: Annotated[str, typer.Option(help="Building / risk name")],
    requirements: Annotated[str, typer.Option(help="ClientRequirements JSON")] = "{}",
    auto_review: Annotated[bool, typer.Option(help="Confirm suggested matches automatically")] = False,
) -> None:
    """Process quotation PDFs for one building."""
    c = get_container()
    reqs = ClientRequirements.model_validate(json.loads(requirements))
    sub, stored = svc.create_submission(
        c,
        client_name=client,
        building_name=building,
        requirements=reqs,
        files=[(f.name, f.read_bytes()) for f in files],
        actor="cli",
    )
    sub = svc.process(c, sub.submission_id, stored)
    if auto_review and sub.status == SubmissionStatus.NEEDS_REVIEW:
        sub = _auto_review(sub, resolve_critical=False)
    _print_submission(sub)


@cli.command()
def retry(submission_id: str) -> None:
    """Process a failed submission again from its stored uploads."""
    c = get_container()
    sub, files = svc.retry(c, submission_id, actor="cli")
    _print_submission(svc.process(c, sub.submission_id, files))


@cli.command()
def status(submission_id: Annotated[str | None, typer.Argument()] = None) -> None:
    """Show one submission, or list all."""
    c = get_container()
    subs = [svc.get_submission(c, submission_id)] if submission_id else c.deps.submissions.list()
    for s in subs:
        _print_submission(s)


@cli.command()
def ask(submission_id: str, question: str) -> None:
    """Ask a question about a submission's quotes (answers are cited)."""
    a = svc.ask(get_container(), submission_id, question)
    typer.echo(a.answer)
    for ci in a.citations:
        typer.echo(
            f'  [{ci.insurer} | p.{ci.page} | {ci.section or "-"}] "{ci.quote}" {"OK" if ci.valid else "UNVERIFIED"}'
        )


@cli.command("eval")
def run_eval(output: Annotated[Path | None, typer.Option(help="Write the JSON report here")] = None) -> None:
    """Run extraction, pipeline, clause-matching and chat evaluations."""
    from quote_comparator.evals import run_all

    report = run_all()
    text = json.dumps(report, indent=2, default=str)
    typer.echo(text)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")


@cli.command()
def dev(
    api_port: Annotated[int | None, typer.Option(help="Preferred API port (default: API_PORT, 8010)")] = None,
    ui_port: Annotated[int | None, typer.Option(help="Preferred UI port (default: UI_PORT, 8501)")] = None,
) -> None:
    """Run the API and the UI together on 127.0.0.1 (next free port if one is busy). Ctrl+C stops both."""
    from quote_comparator import devserver
    from quote_comparator.settings import get_settings

    s = get_settings()
    try:
        code = devserver.run_dev(api_port or s.api_port, ui_port or s.ui_port, say=lambda m: typer.echo(m))
    except devserver.DevServerError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(1) from exc
    raise typer.Exit(code)


@cli.command()
def serve(
    host: Annotated[str, typer.Option(help="0.0.0.0 to accept connections from other machines")] = "127.0.0.1",
    port: Annotated[int | None, typer.Option(help="Default: API_PORT (8010)")] = None,
) -> None:
    """Run the API server only (see `qc dev` for API + UI)."""
    import uvicorn

    from quote_comparator import devserver
    from quote_comparator.settings import get_settings

    port = port or get_settings().api_port
    if host in ("127.0.0.1", "localhost") and not devserver.port_is_free(port):
        typer.echo(f"ERROR: port {port} is already in use. Choose another with --port or API_PORT.", err=True)
        raise typer.Exit(1)
    typer.echo(f"API on http://{host}:{port}  (docs: /docs, health: /health)")
    uvicorn.run("quote_comparator.api.main:app", host=host, port=port)


@cli.command()
def reset(yes: Annotated[bool, typer.Option("--yes", help="Confirm deletion")] = False) -> None:
    """Delete all local data (database, files, cache) under DATA_DIR."""
    from quote_comparator.settings import get_settings

    data_dir = get_settings().data_dir
    if not yes:
        typer.echo(f"This deletes {data_dir.resolve()}. Re-run with --yes to confirm.")
        raise typer.Exit(1)
    try:
        shutil.rmtree(data_dir)
    except FileNotFoundError:
        pass
    except OSError as exc:  # Windows: files are locked while the API, UI or another qc command has them open
        typer.echo(f"Could not delete {data_dir.resolve()}: {exc}. Stop the API and any running qc command first.")
        raise typer.Exit(1) from exc
    typer.echo(f"Deleted {data_dir}")


app = cli  # entry point: [project.scripts] qc = quote_comparator.cli:app
