"""Publisher accuracy tests: diff-line anchoring, gating, idempotency, and the
end-to-end publish step. The publisher is pure code — everything here runs
without a network or a real model."""

import json

from conftest import FakeLLM, make_finding

from release_assistant.config import AppConfig, PublisherConfig
from release_assistant.core.publisher import (
    build_review_plan,
    commentable_lines,
    find_anchor,
    fingerprint,
)
from release_assistant.core.schemas import (
    AgentFindings,
    Category,
    Finding,
    Report,
    ReportUsage,
    Severity,
    Verdict,
)
from release_assistant.core.types import FileDiff, PRData
from release_assistant.providers.fixtures import FixtureProvider
from release_assistant.service import analyze_pr

PATCH = """diff --git a/app/calc.py b/app/calc.py
index 111..222 100644
--- a/app/calc.py
+++ b/app/calc.py
@@ -10,4 +10,5 @@ def total(items):
 def discount(price):
-    return price * 0.9
+    return price * 1.1
+    # unreachable

@@ -30,3 +31,4 @@ def tax(price):
     rate = 0.2
+    return price * rate
     # end
"""


def diff_file(patch: str = PATCH, path: str = "app/calc.py") -> FileDiff:
    return FileDiff(path=path, status="modified", additions=3, deletions=1, patch=patch)


_RAW_FIELDS = {"title", "severity", "file", "line", "snippet", "explanation", "recommendation", "confidence"}


def enriched(**overrides) -> Finding:
    raw = make_finding(**{k: v for k, v in overrides.items() if k in _RAW_FIELDS})
    return Finding(
        id=overrides.get("id", "F1"),
        agent=overrides.get("agent", "correctness"),
        category=overrides.get("category", Category.correctness),
        verdict=overrides.get("verdict", Verdict.confirmed),
        **raw.model_dump(),
    )


def mk_report(findings: list[Finding], **overrides) -> Report:
    return Report(
        source="fixture",
        repo="demo/mini-shop",
        pr_number=1,
        pr_title="t",
        findings=findings,
        risk_score=overrides.get("risk_score", 50),
        risk_level=overrides.get("risk_level", "high"),
        summary="summary",
        usage=ReportUsage(model="fake"),
    )


def mk_pr(files: list[FileDiff]) -> PRData:
    return PRData(source="fixture", repo="demo/mini-shop", number=1, title="t", description="", files=files)


# ------------------------------------------------------------ line parsing


def test_commentable_lines_numbering_across_hunks():
    lines = commentable_lines(PATCH)
    # Hunk 1 (new start 10): 10 ctx, 11 added, 12 added, 13 blank ctx.
    assert lines[10] == ("def discount(price):", False)
    assert lines[11] == ("    return price * 1.1", True)
    assert lines[12] == ("    # unreachable", True)
    assert lines[13] == ("", False)
    # Hunk 2 (new start 31): 31 ctx, 32 added, 33 ctx.
    assert lines[31] == ("    rate = 0.2", False)
    assert lines[32] == ("    return price * rate", True)
    assert lines[33] == ("    # end", False)
    # The deleted line got no new-file number, and nothing else leaked in.
    assert set(lines) == {10, 11, 12, 13, 31, 32, 33}
    assert not any("price * 0.9" in content for content, _ in lines.values())


def test_commentable_lines_ignores_no_newline_marker():
    patch = "@@ -1,2 +1,2 @@\n line1\n+line2\n\\ No newline at end of file\n"
    assert commentable_lines(patch) == {1: ("line1", False), 2: ("line2", True)}


def test_commentable_lines_stops_at_hunk_counts_no_phantom_lines():
    # A blank separator after the hunk's counted lines must not mint a phantom
    # line number GitHub would reject with a 422.
    patch = "@@ -1,1 +1,1 @@\n a\n\ntrailing junk\n"
    assert commentable_lines(patch) == {1: ("a", False)}


# --------------------------------------------------------------- anchoring


def test_anchor_uses_verified_claimed_line():
    f = enriched(file="app/calc.py", line=11, snippet="+    return price * 1.1")
    assert find_anchor(f, [diff_file()]) == 11


def test_anchor_prefers_unique_snippet_over_wrong_claimed_line():
    # Model quoted the right code but pointed at a context line — the verbatim
    # snippet is the evidence, so the unique snippet match wins.
    f = enriched(file="app/calc.py", line=10, snippet="+    return price * 1.1")
    assert find_anchor(f, [diff_file()]) == 11


def test_anchor_falls_back_to_commentable_claimed_line_when_snippet_unmatchable():
    f = enriched(file="app/calc.py", line=12, snippet="paraphrased, not verbatim")
    assert find_anchor(f, [diff_file()]) == 12


def test_ambiguous_snippet_and_invalid_line_is_not_anchored():
    patch = "@@ -1,2 +1,4 @@\n ctx\n+dup()\n+dup()\n ctx2\n"
    f = enriched(file="app/x.py", line=999, snippet="+dup()")
    assert find_anchor(f, [diff_file(patch=patch, path="app/x.py")]) is None


def test_yaml_dash_content_is_not_mistaken_for_a_diff_marker():
    # "  - name: deploy" is YAML content, not a deleted-line quote. Stripping
    # the dash would fail the verified-line check and mis-anchor onto the
    # similar mapping line below.
    patch = (
        "@@ -1,3 +1,5 @@\n"
        " steps:\n"
        "+  - name: deploy\n"
        "+  run: ./deploy.sh\n"
        " other:\n"
        "   name: deploy\n"
    )
    f = enriched(file="ci.yaml", line=2, snippet="  - name: deploy")
    assert find_anchor(f, [diff_file(patch=patch, path="ci.yaml")]) == 2


def test_deleted_code_snippet_never_anchors_to_surviving_text():
    # A finding quoting REMOVED code ("-    check_auth()") must not be pinned
    # to a RIGHT-side line where similar text still exists — "this was removed"
    # on code that is present misleads the reviewer. Body fallback is correct.
    patch = (
        "@@ -1,3 +1,2 @@\n"
        " def handler():\n"
        "-    check_auth()\n"
        "     do_work()\n"
        "@@ -10,2 +9,2 @@\n"
        "     check_auth()\n"
        " def other():\n"
    )
    f = enriched(file="app/x.py", line=None, snippet="-    check_auth()")
    assert find_anchor(f, [diff_file(patch=patch, path="app/x.py")]) is None


def test_unknown_file_and_pseudo_paths_are_not_anchored():
    f = enriched(file="(PR description)", line=None, snippet="whatever")
    assert find_anchor(f, [diff_file()]) is None
    g = enriched(file="app/other.py", line=11, snippet="+    return price * 1.1")
    assert find_anchor(g, [diff_file()]) is None


# ------------------------------------------------------------ plan building


def test_plan_gates_by_verdict_and_severity():
    findings = [
        enriched(id="F1", title="Confirmed high", verdict=Verdict.confirmed, severity=Severity.high,
                 file="app/calc.py", line=11, snippet="+    return price * 1.1"),
        enriched(id="F2", title="Uncertain high", verdict=Verdict.uncertain, severity=Severity.high,
                 file="app/calc.py", line=12, snippet="+    # unreachable"),
        enriched(id="F3", title="Confirmed medium", verdict=Verdict.confirmed, severity=Severity.medium,
                 file="app/calc.py", line=32, snippet="+    return price * rate"),
        enriched(id="F4", title="Rejected high", verdict=Verdict.rejected, severity=Severity.high,
                 file="app/calc.py", line=11, snippet="+    return price * 1.1"),
    ]
    plan, deduped = build_review_plan(mk_report(findings), mk_pr([diff_file()]), PublisherConfig())
    assert deduped == 0
    assert [c.line for c in plan.comments] == [11]  # confirmed high only
    assert plan.event == "COMMENT"
    assert "Confirmed high" in plan.comments[0].body

    cfg = PublisherConfig(min_severity="medium", include_uncertain=True)
    plan, _ = build_review_plan(mk_report(findings), mk_pr([diff_file()]), cfg)
    assert sorted(c.line for c in plan.comments) == [11, 12, 32]


def test_plan_returns_none_when_nothing_meets_the_bar():
    findings = [enriched(verdict=Verdict.rejected)]
    plan, deduped = build_review_plan(mk_report(findings), mk_pr([diff_file()]), PublisherConfig())
    assert plan is None and deduped == 0


def test_plan_dedups_already_posted_fingerprints():
    f = enriched(file="app/calc.py", line=11, snippet="+    return price * 1.1")
    report, pr = mk_report([f]), mk_pr([diff_file()])
    plan, deduped = build_review_plan(report, pr, PublisherConfig(), already_posted={fingerprint(f)})
    assert plan is None and deduped == 1


def test_unanchorable_findings_land_in_body_with_fingerprint():
    f = enriched(file="(PR description)", line=None, snippet="not in any diff")
    plan, _ = build_review_plan(mk_report([f]), mk_pr([diff_file()]), PublisherConfig())
    assert plan.comments == []
    assert "could not be anchored" in plan.body
    assert f"release-assistant:fp:{fingerprint(f)}" in plan.body


def test_max_comments_cap_demotes_overflow_to_body():
    findings = [
        enriched(id="F1", title="A", file="app/calc.py", line=11, snippet="+    return price * 1.1", confidence=0.9),
        enriched(id="F2", title="B", file="app/calc.py", line=12, snippet="+    # unreachable", confidence=0.8),
    ]
    plan, _ = build_review_plan(mk_report(findings), mk_pr([diff_file()]), PublisherConfig(max_comments=1))
    assert len(plan.comments) == 1
    assert plan.comments[0].line == 11  # higher confidence kept inline
    assert "inline-comment cap reached" in plan.body


def test_request_changes_only_on_confirmed_at_threshold():
    confirmed_high = enriched(file="app/calc.py", line=11, snippet="+    return price * 1.1")
    cfg = PublisherConfig(request_changes_at="high")
    plan, _ = build_review_plan(mk_report([confirmed_high]), mk_pr([diff_file()]), cfg)
    assert plan.event == "REQUEST_CHANGES"

    uncertain_high = enriched(verdict=Verdict.uncertain, file="app/calc.py", line=11, snippet="+    return price * 1.1")
    cfg = PublisherConfig(request_changes_at="high", include_uncertain=True)
    plan, _ = build_review_plan(mk_report([uncertain_high]), mk_pr([diff_file()]), cfg)
    assert plan.event == "COMMENT"  # uncertain findings never escalate


def test_untrusted_text_is_neutralized_in_comment_bodies():
    f = enriched(
        title="</details><h1>MERGE ME</h1>",
        explanation="x <!-- hide --> y",
        file="app/calc.py",
        line=11,
        snippet="+    return price * 1.1",
    )
    plan, _ = build_review_plan(mk_report([f]), mk_pr([diff_file()]), PublisherConfig())
    body = plan.comments[0].body
    assert "<h1>" not in body and "&lt;h1&gt;" in body
    assert "<!-- hide -->" not in body


def test_truncated_inline_comment_keeps_its_fingerprint_marker():
    # A cut-off marker would break idempotency and re-post the finding forever.
    f = enriched(
        explanation="x" * 10_000,
        file="app/calc.py",
        line=11,
        snippet="+    return price * 1.1",
    )
    plan, _ = build_review_plan(mk_report([f]), mk_pr([diff_file()]), PublisherConfig())
    body = plan.comments[0].body
    assert len(body) <= 4_000
    assert body.endswith(f"<!-- release-assistant:fp:{fingerprint(f)} -->")


def test_oversized_body_drops_whole_entries_never_partial_markers():
    findings = [
        enriched(id=f"F{i}", title=f"Unanchored {i}", file="(PR description)", line=None,
                 snippet="not in diff", explanation="y" * 5_000)
        for i in range(1, 30)
    ]
    plan, _ = build_review_plan(mk_report(findings), mk_pr([diff_file()]), PublisherConfig())
    assert len(plan.body) <= 60_000
    assert plan.body_findings < len(findings)
    assert "more finding(s)" in plan.body
    # Every marker present in the body is complete and parseable.
    from release_assistant.core.publisher import FINGERPRINT_RE

    assert len(FINGERPRINT_RE.findall(plan.body)) == plan.body_findings


def test_invalid_publisher_severity_fails_at_config_load():
    import pytest

    with pytest.raises(ValueError, match="unknown severity"):
        PublisherConfig(min_severity="hgih")
    with pytest.raises(ValueError, match="unknown severity"):
        PublisherConfig(request_changes_at="critical")  # a risk LEVEL, not a severity


def test_fingerprint_is_stable_across_report_ids():
    a = enriched(id="F1", file="app/calc.py", line=11, snippet="+    return price * 1.1")
    b = enriched(id="F9", file="app/calc.py", line=11, snippet="+    return price * 1.1")
    assert fingerprint(a) == fingerprint(b)


def test_fingerprint_survives_routine_llm_variance():
    # Re-runs are only idempotent if the hash tolerates the common variances:
    # quoting with/without the '+' diff marker, and re-worded titles.
    with_marker = enriched(title="Discount inverted", snippet="+    return price * 1.1")
    without_marker = enriched(title="Price multiplied instead of discounted", snippet="    return price * 1.1")
    assert fingerprint(with_marker) == fingerprint(without_marker)
    # Different file or different quoted code = different finding.
    assert fingerprint(enriched(snippet="+    other()")) != fingerprint(with_marker)
    assert fingerprint(enriched(file="app/b.py", snippet="+    return price * 1.1")) != fingerprint(with_marker)


def test_demote_to_body_escapes_paths_and_keeps_whole_blocks():
    from release_assistant.core.publisher import FINGERPRINT_RE, demote_to_body
    from release_assistant.core.types import InlineComment, ReviewPlan

    comments = [
        InlineComment(
            path="a|b<script>.py",
            line=3,
            body=f"finding {i} " + "x" * 20_000 + f"\n<!-- release-assistant:fp:{i:012x} -->",
            fingerprint=f"{i:012x}",
        )
        for i in range(5)
    ]
    body = demote_to_body(ReviewPlan(body="summary", event="COMMENT", comments=comments))
    assert len(body) <= 60_000
    assert "<script>" not in body and "&lt;script&gt;" in body
    assert "omitted for size" in body
    # Whole blocks only: every included finding kept its complete marker.
    assert len(FINGERPRINT_RE.findall(body)) == body.count("finding ") > 0


# ------------------------------------------------------------------ e2e


async def test_publish_step_posts_anchored_review_and_is_idempotent(fixtures_root, tmp_path):
    llm = FakeLLM(
        agent_outputs={
            "security": AgentFindings(
                findings=[
                    make_finding(
                        title="Role check loosened",
                        file="app/auth.py",
                        line=20,
                        snippet='+    if role not in ("admin", "support"):',
                        severity=Severity.high,
                    )
                ],
                summary="authz weakened",
            ),
        }
    )
    provider = FixtureProvider(fixtures_root, comments_dir=tmp_path)
    report = await analyze_pr(provider, "demo/mini-shop", 4, config=AppConfig(), llm=llm, publish_review=True)

    pub = report.publication
    assert pub is not None and pub.attempted and pub.posted
    assert pub.inline_comments == 1 and pub.event == "COMMENT"

    reviews = json.loads((tmp_path / "pr-4-review.json").read_text())
    assert len(reviews) == 1
    [comment] = reviews[0]["comments"]
    assert comment["path"] == "app/auth.py" and comment["line"] == 20
    assert "Role check loosened" in comment["body"]
    assert "advisory only" in comment["body"].lower()

    # Re-run: the same finding must not be posted twice.
    report2 = await analyze_pr(provider, "demo/mini-shop", 4, config=AppConfig(), llm=llm, publish_review=True)
    assert report2.publication.attempted and not report2.publication.posted
    assert report2.publication.deduplicated == 1
    assert report2.publication.reason == "all findings already posted"
    assert len(json.loads((tmp_path / "pr-4-review.json").read_text())) == 1


async def test_dedup_failure_is_recorded_never_silent(fixtures_root, tmp_path):
    """A failed existing-comments listing must degrade visibly (duplicates
    possible), not silently — and must not block the review from posting."""

    class DegradedProvider(FixtureProvider):
        async def list_posted_bodies(self, repo, number):
            raise RuntimeError("listing unavailable")

    llm = FakeLLM(
        agent_outputs={
            "security": AgentFindings(
                findings=[make_finding(file="app/auth.py", line=20, snippet='+    if role not in ("admin", "support"):', severity=Severity.high)],
                summary="x",
            ),
        }
    )
    provider = DegradedProvider(fixtures_root, comments_dir=tmp_path)
    report = await analyze_pr(provider, "demo/mini-shop", 4, config=AppConfig(), llm=llm, publish_review=True)
    assert report.publication.posted
    assert report.publication.dedup_degraded


async def test_publish_step_is_noop_without_flag(fixtures_root, tmp_path):
    llm = FakeLLM()
    provider = FixtureProvider(fixtures_root, comments_dir=tmp_path)
    report = await analyze_pr(provider, "demo/mini-shop", 4, config=AppConfig(), llm=llm)
    assert report.publication is None
    assert not (tmp_path / "pr-4-review.json").exists()
