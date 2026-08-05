"""Orchestration entry point shared by every interface (CLI, Action, server).

analyze_pr() is the one function that runs the whole agent. Interfaces differ
only in where the PR reference comes from and where the report goes.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import AppConfig, load_config
from .core.llm import ChatModelClient, LLMClient
from .core.workflow import AgentWorkflow
from .core.report import to_markdown
from .core.sanitizer import Sanitizer, build_sanitizer
from .core.schemas import Report
from .providers.base import RepoProvider


async def analyze_pr(
    provider: RepoProvider,
    repo: str,
    number: int,
    config: AppConfig | None = None,
    llm: LLMClient | None = None,
    sanitizer: Sanitizer | None = None,
    publish_review: bool = False,
) -> Report:
    """Run the pipeline. With publish_review=True the workflow's publish step
    posts verified findings back to the PR as a line-anchored review (the
    outcome lands in report.publication); otherwise the run is read-only."""
    config = config or load_config()
    llm = llm or ChatModelClient(config.llm)
    sanitizer = sanitizer or build_sanitizer(config.sanitizer.engine)

    pr = await provider.get_pr(repo, number)
    graph = AgentWorkflow(
        config=config,
        llm=llm,
        sanitizer=sanitizer,
        publisher=provider if publish_review else None,
    ).build()
    state = await graph.ainvoke({"pr": pr, "findings": [], "usage": []})
    return state["report"]


def save_report(report: Report, reports_dir: str | Path = "reports") -> Path:
    directory = Path(reports_dir)
    directory.mkdir(parents=True, exist_ok=True)
    slug = report.repo.replace("/", "_")
    path = directory / f"{slug}-pr-{report.pr_number}.json"
    path.write_text(json.dumps(report.model_dump(mode="json"), indent=2))
    return path


async def post_report(provider: RepoProvider, report: Report) -> str:
    return await provider.post_comment(report.repo, report.pr_number, to_markdown(report))
