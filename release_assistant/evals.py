"""Eval harness — the accuracy regression gate.

Runs the full pipeline over every seeded fixture and scores the resulting
reports against evals/golden.yaml (known planted defects). Any model, prompt,
or vendor change must re-run this and stay above the thresholds.

Scoring:
- expected matchers must each match a distinct reported finding → hit, else miss
- unmatched findings that fit an `acceptable` matcher are neutral
- all other reported findings are false positives
- precision = hits / (hits + false positives), recall = hits / (hits + misses)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .config import AppConfig
from .core.llm import LLMClient
from .core.schemas import Finding, Report
from .providers.fixtures import FixtureProvider
from .service import analyze_pr, save_report


@dataclass
class Matcher:
    id: str = ""
    categories: list[str] = field(default_factory=list)
    file_contains: str = ""
    keywords_any: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> "Matcher":
        return cls(
            id=data.get("id", ""),
            categories=list(data.get("categories") or []),
            file_contains=(data.get("file_contains") or "").lower(),
            keywords_any=[k.lower() for k in (data.get("keywords_any") or [])],
        )

    def matches(self, finding: Finding) -> bool:
        if self.categories and finding.category.value not in self.categories:
            return False
        if self.file_contains and self.file_contains not in finding.file.lower():
            return False
        if self.keywords_any:
            text = f"{finding.title} {finding.explanation}".lower()
            if not any(k in text for k in self.keywords_any):
                return False
        return True


@dataclass
class FixtureScore:
    fixture: str
    name: str
    hits: list[str] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)
    false_positives: list[str] = field(default_factory=list)
    neutral: int = 0
    risk: str = ""


def score_fixture(fixture_key: str, spec: dict, report: Report) -> FixtureScore:
    expected = [Matcher.from_dict(e) for e in (spec.get("expected") or [])]
    # Most-specific expectations claim findings first so a loosely-worded
    # matcher can't steal the finding a stricter one was written for.
    expected.sort(key=lambda m: -(bool(m.file_contains) + bool(m.keywords_any) + bool(m.categories)))
    acceptable = [Matcher.from_dict(a) for a in (spec.get("acceptable") or [])]
    remaining = list(report.active_findings)

    score = FixtureScore(
        fixture=fixture_key,
        name=spec.get("name", fixture_key),
        risk=f"{report.risk_level} ({report.risk_score})",
    )
    for exp in expected:
        match = next((f for f in remaining if exp.matches(f)), None)
        if match is not None:
            score.hits.append(exp.id or match.title)
            remaining.remove(match)
        else:
            score.misses.append(exp.id or "(unnamed expectation)")

    for finding in remaining:
        if any(a.matches(finding) for a in acceptable):
            score.neutral += 1
        else:
            score.false_positives.append(f"{finding.id}: {finding.title} [{finding.category.value}]")
    return score


async def run_evals(
    config: AppConfig | None = None,
    llm: LLMClient | None = None,
    fixtures_dir: str | Path = "demo/fixtures",
    golden_path: str | Path = "evals/golden.yaml",
    reports_dir: str | Path = "reports",
) -> tuple[bool, list[FixtureScore], dict]:
    golden = yaml.safe_load(Path(golden_path).read_text())
    provider = FixtureProvider(fixtures_dir, comments_dir=reports_dir)

    scores: list[FixtureScore] = []
    for fixture_key, spec in golden["fixtures"].items():
        number = int(fixture_key.split("-", 1)[1])
        report = await analyze_pr(provider, "demo/mini-shop", number, config=config, llm=llm)
        save_report(report, reports_dir)
        scores.append(score_fixture(fixture_key, spec, report))

    tp = sum(len(s.hits) for s in scores)
    fn = sum(len(s.misses) for s in scores)
    fp = sum(len(s.false_positives) for s in scores)
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0

    thresholds = golden.get("thresholds", {})
    passed = precision >= thresholds.get("min_precision", 0.0) and recall >= thresholds.get("min_recall", 0.0)
    metrics = {
        "true_positives": tp,
        "false_negatives": fn,
        "false_positives": fp,
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "min_precision": thresholds.get("min_precision", 0.0),
        "min_recall": thresholds.get("min_recall", 0.0),
    }
    return passed, scores, metrics


def render_eval_results(passed: bool, scores: list[FixtureScore], metrics: dict) -> None:
    from rich.console import Console
    from rich.table import Table

    console = Console()
    table = Table(title="Golden-set evaluation", header_style="bold")
    table.add_column("Fixture")
    table.add_column("Scenario")
    table.add_column("Risk")
    table.add_column("Hits", style="green")
    table.add_column("Misses", style="red")
    table.add_column("False positives", style="yellow")
    for s in scores:
        table.add_row(
            s.fixture,
            s.name,
            s.risk,
            "\n".join(s.hits) or "—",
            "\n".join(s.misses) or "—",
            "\n".join(s.false_positives) or "—",
        )
    console.print(table)

    verdict = "[bold green]PASSED[/bold green]" if passed else "[bold red]FAILED[/bold red]"
    console.print(
        f"\n{verdict}  precision {metrics['precision']:.2f} (min {metrics['min_precision']}) · "
        f"recall {metrics['recall']:.2f} (min {metrics['min_recall']}) · "
        f"TP {metrics['true_positives']} / FP {metrics['false_positives']} / FN {metrics['false_negatives']}\n"
    )
