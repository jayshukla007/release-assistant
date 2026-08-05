"""Command-line interface — entry point 1 of 3 (CLI, GitHub Action, webhook server).

All entry points call the same service.analyze_pr(); they differ only in where
the PR reference comes from and where the report goes.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import typer
from rich.console import Console

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    help="Engineering Release Assistant — AI agent that analyzes PRs into risk-scored, verified review reports.",
)
console = Console()


@app.command()
def analyze(
    repo: str = typer.Argument(..., help="GitHub repository, e.g. fastapi/fastapi"),
    pr: int = typer.Argument(..., help="Pull request number"),
    post: bool = typer.Option(False, "--post", help="Post the report as a PR comment (needs GITHUB_TOKEN)"),
    post_review: bool = typer.Option(
        False,
        "--post-review",
        help="Post verified findings as line-anchored review comments on the PR (needs GITHUB_TOKEN)",
    ),
    reports_dir: Path = typer.Option(Path("reports"), help="Where report JSON files are written"),
    config_path: Path = typer.Option(None, "--config", help="Path to config.yaml"),
):
    """Analyze any public GitHub PR (read-only works without any GitHub token)."""
    from .config import load_config
    from .core.report import render_terminal
    from .providers.github import GitHubProvider
    from .service import analyze_pr, post_report, save_report

    async def run():
        provider = GitHubProvider()
        report = await analyze_pr(provider, repo, pr, config=load_config(config_path), publish_review=post_review)
        path = save_report(report, reports_dir)
        render_terminal(report)
        console.print(f"[dim]report: {path}[/dim]")
        if post:
            url = await post_report(provider, report)
            console.print(f"[green]comment posted:[/green] {url}")
        if report.publication is not None:
            p = report.publication
            if p.posted:
                console.print(
                    f"[green]review posted:[/green] {p.url} "
                    f"[dim]({p.inline_comments} inline, {p.body_findings} in body, {p.deduplicated} already posted, event {p.event})[/dim]"
                )
                if p.demoted:
                    console.print("[yellow]note:[/yellow] GitHub rejected the inline anchors (PR updated since analysis?) — findings were posted in the review body instead")
            else:
                console.print(f"[yellow]review not posted:[/yellow] {p.reason}")
            if p.dedup_degraded:
                console.print("[yellow]note:[/yellow] could not list existing comments — duplicate comments are possible on this run")

    asyncio.run(run())


@app.command()
def demo(
    pr: int = typer.Argument(None, help="Fixture PR number (1-7); omit to analyze all"),
    fixtures_dir: Path = typer.Option(Path("demo/fixtures"), help="Fixture directory"),
    reports_dir: Path = typer.Option(Path("reports"), help="Where report JSON files are written"),
    config_path: Path = typer.Option(None, "--config", help="Path to config.yaml"),
):
    """Analyze the seeded demo PRs (no GitHub account needed), then rebuild the dashboard."""
    from .config import load_config
    from .core.report import render_terminal
    from .dashboard import generate_dashboard
    from .providers.fixtures import FixtureProvider
    from .service import analyze_pr, save_report

    provider = FixtureProvider(fixtures_dir, comments_dir=reports_dir)
    numbers = [pr] if pr is not None else provider.list_prs()
    config = load_config(config_path)

    async def run():
        for number in numbers:
            console.rule(f"fixture PR #{number}")
            report = await analyze_pr(provider, "demo/mini-shop", number, config=config)
            save_report(report, reports_dir)
            render_terminal(report)

    asyncio.run(run())
    out = generate_dashboard(reports_dir)
    console.print(f"[bold green]dashboard:[/bold green] open {out} in a browser")


@app.command("eval")
def eval_cmd(
    fixtures_dir: Path = typer.Option(Path("demo/fixtures")),
    golden: Path = typer.Option(Path("evals/golden.yaml")),
    reports_dir: Path = typer.Option(Path("reports")),
    config_path: Path = typer.Option(None, "--config"),
):
    """Run the golden-set accuracy evaluation (the regression gate for any model/prompt change)."""
    from .config import load_config
    from .dashboard import generate_dashboard
    from .evals import render_eval_results, run_evals

    passed, scores, metrics = asyncio.run(
        run_evals(config=load_config(config_path), fixtures_dir=fixtures_dir, golden_path=golden, reports_dir=reports_dir)
    )
    render_eval_results(passed, scores, metrics)
    generate_dashboard(reports_dir)
    if not passed:
        raise typer.Exit(code=1)


@app.command()
def dashboard(
    reports_dir: Path = typer.Option(Path("reports")),
    out: Path = typer.Option(Path("dashboard/index.html")),
    fragment: bool = typer.Option(False, "--fragment", help="Emit a body fragment (for hosts that supply their own <head>/<body>)"),
):
    """Regenerate the static Release Readiness dashboard from saved reports."""
    from .dashboard import generate_dashboard

    path = generate_dashboard(reports_dir, out, fragment=fragment)
    console.print(f"[bold green]dashboard:[/bold green] open {path} in a browser")


@app.command()
def serve(
    host: str = typer.Option("0.0.0.0"),
    port: int = typer.Option(8000),
):
    """Run the webhook server (entry point 3 — the deployed-service shape)."""
    import uvicorn

    uvicorn.run("release_assistant.server:app", host=host, port=port)


if __name__ == "__main__":
    app()
