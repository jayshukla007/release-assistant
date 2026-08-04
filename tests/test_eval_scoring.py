from conftest import make_finding

from release_assistant.core.schemas import Category, Finding, Report, ReportUsage, Verdict
from release_assistant.evals import score_fixture


def _report(findings):
    return Report(
        source="fixture", repo="demo/mini-shop", pr_number=1, pr_title="t",
        findings=findings, usage=ReportUsage(model="fake"),
    )


def _finding(idx, category, title, file="app/discounts.py", verdict=Verdict.confirmed):
    raw = make_finding(title=title, file=file)
    return Finding(id=f"F{idx}", analyzer="x", category=category, verdict=verdict, **raw.model_dump())


def test_hits_misses_and_false_positives():
    spec = {
        "expected": [
            {"id": "boundary", "categories": ["correctness"], "file_contains": "discounts", "keywords_any": ["boundary"]},
            {"id": "coupon", "categories": ["correctness"], "keywords_any": ["coupon"]},
        ],
        "acceptable": [{"categories": ["testing"]}],
    }
    report = _report([
        _finding(1, Category.correctness, "Gold tier boundary excludes $250"),
        _finding(2, Category.testing, "No tests updated"),
        _finding(3, Category.security, "Bogus unrelated claim"),
    ])
    score = score_fixture("pr-1", spec, report)
    assert score.hits == ["boundary"]
    assert score.misses == ["coupon"]
    assert score.neutral == 1
    assert len(score.false_positives) == 1


def test_rejected_findings_do_not_count():
    spec = {"expected": [], "acceptable": []}
    report = _report([_finding(1, Category.correctness, "Rejected one", verdict=Verdict.rejected)])
    score = score_fixture("pr-6", spec, report)
    assert score.false_positives == [] and score.hits == [] and score.misses == []
