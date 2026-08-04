import pytest

from release_assistant.core.analyzers import REGISTRY
from release_assistant.core.types import FileDiff, PRData
from release_assistant.providers.fixtures import FixtureProvider


def spec(name):
    return next(s for s in REGISTRY if s.name == name)


async def test_migration_pr_triggers_migration_analyzer(fixtures_root):
    pr = await FixtureProvider(fixtures_root).get_pr("demo/mini-shop", 2)
    assert spec("migration").trigger(pr)[0] is True
    assert spec("alignment").trigger(pr)[0] is True


async def test_non_migration_pr_skips_migration_analyzer(fixtures_root):
    pr = await FixtureProvider(fixtures_root).get_pr("demo/mini-shop", 6)
    should_run, reason = spec("migration").trigger(pr)
    assert should_run is False and reason


def test_docs_only_pr_skips_code_analyzers():
    pr = PRData(
        source="fixture", repo="x/y", number=1, title="docs", description="",
        files=[FileDiff(path="docs/guide.md", status="modified", additions=3, deletions=1, patch="")],
    )
    assert spec("correctness").trigger(pr)[0] is False
    assert spec("security").trigger(pr)[0] is False
    assert spec("testing").trigger(pr)[0] is False


def test_no_ticket_skips_alignment():
    pr = PRData(
        source="fixture", repo="x/y", number=1, title="t", description="",
        files=[FileDiff(path="app/x.py", status="modified", additions=1, deletions=0, patch="")],
        ticket=None,
    )
    should_run, reason = spec("alignment").trigger(pr)
    assert should_run is False
