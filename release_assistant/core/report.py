"""Report renderers.

The Report JSON is the single source of truth; this module renders it as
(1) a markdown PR comment and (2) rich terminal output. The dashboard is a
third rendering (see release_assistant/dashboard.py).
"""

from __future__ import annotations

import re

from .schemas import Report, Verdict

RISK_BADGE = {"low": "🟢", "medium": "🟡", "high": "🟠", "critical": "🔴"}
SEVERITY_BADGE = {"blocker": "⛔", "high": "🔴", "medium": "🟠", "low": "🟡", "info": "ℹ️"}


MAX_COMMENT_CHARS = 60_000  # GitHub rejects comments over 65,536


def escape_md(text: str) -> str:
    """Neutralize untrusted text for markdown/HTML contexts in the comment.

    Findings quote PR-author content and are authored by the model, so any of
    it may be attacker-influenced. Without this, a finding title can close our
    <details> block and inject a forged "Risk: LOW — cleared to merge" heading,
    or an HTML comment can hide the advisory-only disclaimer.

    Public: shared by every renderer that posts untrusted text to markdown
    surfaces (this module and core/publisher.py).
    """
    out = str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    out = out.replace("|", "&#124;")
    return re.sub(r"\s*\r?\n\s*", " ", out).strip()


def fence(snippet: str) -> str:
    """A fence longer than any backtick run in the (attacker-quoted) snippet,
    so diff content can never break out of the code block. Public: shared with
    core/publisher.py."""
    longest = max((len(m) for m in re.findall(r"`+", snippet)), default=0)
    return "`" * max(3, longest + 1)


# Internal shorthands for this module's renderers.
_md = escape_md
_fence = fence


def to_markdown(report: Report) -> str:
    lines: list[str] = []
    badge = RISK_BADGE.get(report.risk_level, "⚪")
    lines.append(f"## 🤖 Release Assistant — {badge} Risk: **{report.risk_level.upper()}** ({report.risk_score}/100)")
    lines.append("")
    lines.append(_md(report.summary))
    lines.append("")

    if report.injection_signals:
        lines.append("> ⚠️ **Manipulation attempt detected:** this PR contains text attempting to influence automated review tooling. The agent ignored it; reviewers should not.")
        lines.append("")

    active = report.active_findings
    if active:
        lines.append("| # | Severity | Category | Finding | File | Verdict |")
        lines.append("|---|----------|----------|---------|------|---------|")
        for f in active:
            verdict = f.verdict.value if f.verdict else "—"
            lines.append(
                f"| {f.id} | {SEVERITY_BADGE.get(f.severity.value, '')} {f.severity.value} | {f.category.value} "
                f"| {_md(f.title)} | `{_md(f.file)}` | {verdict} |"
            )
        lines.append("")
        for f in active:
            location = f"`{_md(f.file)}`" + (f" line {int(f.line)}" if f.line else "")
            lines.append(f"<details><summary><b>{f.id} — {_md(f.title)}</b> ({f.severity.value}, {f.agent})</summary>")
            lines.append("")
            lines.append(f"**Where:** {location}")
            lines.append("")
            if f.snippet.strip():
                fence = _fence(f.snippet)
                lines.append(fence)
                lines.append(f.snippet.strip()[:600])
                lines.append(fence)
            lines.append(f"**Why it matters:** {_md(f.explanation)}")
            lines.append("")
            lines.append(f"**Suggested fix:** {_md(f.recommendation)}")
            lines.append("")
            if f.verification_reason:
                lines.append(f"*Verification:* {_md(f.verification_reason)}")
            lines.append("</details>")
            lines.append("")
    else:
        lines.append("✅ No findings survived verification — no significant risks identified in this change.")
        lines.append("")

    rejected = report.rejected_findings
    if rejected:
        lines.append(f"<details><summary>🗑️ {len(rejected)} candidate finding(s) rejected by the verification pass (false-positive filter)</summary>")
        lines.append("")
        for f in rejected:
            lines.append(f"- **{_md(f.title)}** (`{_md(f.file)}`, {f.agent}) — {_md(f.verification_reason or '')}")
        lines.append("</details>")
        lines.append("")

    meta: list[str] = []
    if report.ticket:
        meta.append(f"ticket {_md(report.ticket.id)}")
    meta.append(f"agents: {', '.join(report.agents_run) or 'none'}")
    if report.agents_failed:
        meta.append("⚠️ AGENTS FAILED (coverage incomplete): " + "; ".join(f"{k} ({v[:80]})" for k, v in report.agents_failed.items()))
    if report.agents_skipped:
        meta.append("skipped: " + "; ".join(f"{k} ({v})" for k, v in report.agents_skipped.items()))
    if report.redactions:
        meta.append("redactions: " + ", ".join(f"{r.label}×{r.count}" for r in report.redactions))
    if report.excluded_files:
        meta.append(f"files excluded by policy: {len(report.excluded_files)}")
    lines.append(f"*{' · '.join(meta)}*")
    lines.append("")
    lines.append(
        f"*Model: {report.usage.model} · {report.usage.total_tokens:,} tokens · "
        f"est. ${report.usage.est_cost_usd:.4f} at paid-tier prices · "
        f"Advisory only — a human makes the merge decision.*"
    )
    body = "\n".join(lines)
    if len(body) > MAX_COMMENT_CHARS:
        body = body[:MAX_COMMENT_CHARS] + "\n\n*… report truncated to fit GitHub's comment limit; full report in the run artifact.*"
    return body


def render_terminal(report: Report) -> None:
    from rich.console import Console
    from rich.markup import escape
    from rich.panel import Panel
    from rich.table import Table

    # markup=False: a PR title containing "[/]" would otherwise raise
    # MarkupError and abort the run before the report is posted — letting an
    # author suppress their own review with two characters.
    console = Console(markup=True, highlight=False)
    safe = escape  # untrusted text must be escaped at every interpolation
    level_colors = {"low": "green", "medium": "yellow", "high": "dark_orange", "critical": "red"}
    color = level_colors.get(report.risk_level, "white")

    console.print()
    console.print(
        Panel(
            f"[bold {color}]Risk: {report.risk_level.upper()} ({report.risk_score}/100)[/]\n{safe(report.summary)}",
            title=safe(f"Release Assistant — {report.repo} PR #{report.pr_number}: {report.pr_title}"),
            border_style=color,
        )
    )

    active = report.active_findings
    if active:
        table = Table(show_lines=False, header_style="bold")
        table.add_column("ID", width=4)
        table.add_column("Severity")
        table.add_column("Category")
        table.add_column("Finding", overflow="fold", max_width=58)
        table.add_column("File", overflow="fold", max_width=34)
        table.add_column("Verdict")
        severity_colors = {"blocker": "red bold", "high": "red", "medium": "dark_orange", "low": "yellow", "info": "cyan"}
        for f in active:
            table.add_row(
                f.id,
                f"[{severity_colors.get(f.severity.value, 'white')}]{f.severity.value}[/]",
                f.category.value,
                safe(f.title),
                safe(f.file + (f":{f.line}" if f.line else "")),
                f.verdict.value if f.verdict else "—",
            )
        console.print(table)

        console.print("[bold]Details:[/bold]")
        for f in active:
            console.print(f"  [bold]{f.id}[/] {safe(f.title)}")
            console.print(f"     [dim]why:[/dim] {safe(f.explanation)}")
            console.print(f"     [dim]fix:[/dim] {safe(f.recommendation)}")
    else:
        console.print("[green]✅ No findings survived verification — change looks clean.[/green]")

    rejected = report.rejected_findings
    if rejected:
        console.print(f"\n[dim]🗑️  Verifier rejected {len(rejected)} candidate finding(s) (false-positive filter):[/dim]")
        for f in rejected:
            console.print(f"  [dim]- {safe(f.title)} — {safe(f.verification_reason or '')}[/dim]")

    if report.injection_signals:
        console.print("\n[red bold]⚠️  Prompt-injection signals detected in PR content[/red bold]")
        for s in report.injection_signals[:5]:
            console.print(f"  [red]{safe(s)}[/red]")

    if report.redactions:
        console.print("\n[dim]Redactions applied before LLM transmission: " + ", ".join(f"{r.label}×{r.count}" for r in report.redactions) + "[/dim]")

    if report.agents_failed:
        console.print(f"\n[red bold]⚠️  Agent failures (coverage incomplete): {', '.join(report.agents_failed)}[/red bold]")
    console.print(
        f"\n[dim]agents: {', '.join(report.agents_run) or 'none'}"
        + (f" · skipped: {', '.join(report.agents_skipped)}" if report.agents_skipped else "")
        + f" · {report.usage.total_tokens:,} tokens · est. ${report.usage.est_cost_usd:.4f} (paid-tier) · model {report.usage.model}[/dim]"
    )
    console.print()
