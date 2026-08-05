"""Publisher: turn a finished Report into a line-anchored PR review plan.

This step is pure and deterministic — no LLM calls. All judgment already
happened upstream (agents + verifier); the publisher only decides WHERE each
surviving finding can be safely displayed:

- inline, when the finding's location is verifiable against the diff
  (a wrongly anchored comment misleads the reviewer, so anchoring is
  conservative: verified line > unique snippet match > commentable line);
- in the review body, when it cannot be anchored (lossless fallback).

Idempotency: every posted finding carries a hidden fingerprint marker; re-runs
skip findings whose fingerprint is already present on the PR.
"""

from __future__ import annotations

import hashlib
import re
from typing import Iterable

from ..config import PublisherConfig
from .report import MAX_COMMENT_CHARS, RISK_BADGE, SEVERITY_BADGE, escape_md as _md, fence as _fence
from .schemas import SEVERITY_ORDER, Finding, Report, Severity, Verdict
from .types import FileDiff, InlineComment, PRData, ReviewPlan

# Hidden HTML comment embedded in everything we post; used to recognize our
# own comments on later runs. The hex group is the finding fingerprint.
FINGERPRINT_MARKER = "<!-- release-assistant:fp:{fp} -->"
FINGERPRINT_RE = re.compile(r"<!-- release-assistant:fp:([0-9a-f]{12}) -->")

MAX_INLINE_BODY_CHARS = 4_000  # generous; GitHub's hard cap is 65,536
MAX_REVIEW_BODY_CHARS = MAX_COMMENT_CHARS  # one shared margin under GitHub's 65,536 cap


def fingerprint(finding: Finding) -> str:
    """Best-effort identity of a finding across runs.

    Keyed on category + file + NORMALIZED snippet (diff '+' markers and
    whitespace stripped) so the two most common run-to-run LLM variances —
    quoting with or without the '+' marker, and re-worded titles — do not
    change the hash. Model paraphrasing of the snippet itself still defeats
    dedup (accepted: a rare duplicate comment is recoverable, a suppressed
    finding is not)."""
    normalized = "\n".join(_snippet_variants(finding.snippet, plus_stripped_only=True))
    key = f"{finding.category.value}\n{finding.file}\n{normalized}"
    return hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:12]


def extract_fingerprints(bodies: Iterable[str]) -> set[str]:
    """Our fingerprint markers found in already-posted comment bodies."""
    found: set[str] = set()
    for body in bodies:
        found.update(FINGERPRINT_RE.findall(body or ""))
    return found


# ---------------------------------------------------------------------------
# Diff anchoring
# ---------------------------------------------------------------------------

_HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def commentable_lines(patch: str) -> dict[int, tuple[str, bool]]:
    """NEW-file line number -> (content, was_added) for every line GitHub
    accepts an inline comment on (RIGHT side: added and context lines).

    Deleted lines don't advance the new-file counter and are not commentable
    on the RIGHT side, so they are excluded. Hunk extent is tracked from the
    @@ header's line COUNTS — once a hunk's lines are consumed, trailing text
    (commit trailers, stray separators) can never mint phantom line numbers
    that GitHub would reject.
    """
    lines: dict[int, tuple[str, bool]] = {}
    new_line = None
    remaining_old = remaining_new = 0
    for raw in patch.splitlines():
        header = _HUNK_RE.match(raw)
        if header:
            remaining_old = int(header.group(1) or 1)
            new_line = int(header.group(2))
            remaining_new = int(header.group(3) or 1)
            continue
        if new_line is None or (remaining_old <= 0 and remaining_new <= 0):
            continue
        if raw.startswith("\\"):  # "\ No newline at end of file" — annotation, not a line
            continue
        if raw.startswith("+"):
            lines[new_line] = (raw[1:], True)
            new_line += 1
            remaining_new -= 1
        elif raw.startswith("-"):
            remaining_old -= 1
        elif raw.startswith(" ") or raw == "":
            lines[new_line] = (raw[1:], False)
            new_line += 1
            remaining_old -= 1
            remaining_new -= 1
        else:
            # Any other prefix ends the current hunk (defensive: malformed diff).
            new_line = None
    return lines


def _snippet_variants(snippet: str, plus_stripped_only: bool = False) -> list[str]:
    """Snippet lines normalized for content matching, ordered most- to
    least-verbatim: raw stripped lines first, then '+'-stripped variants.

    Only the ADDED-line marker '+' is ever stripped. A leading '-' is left
    alone on purpose: it is ambiguous between a diff deletion marker and real
    content (YAML list items, markdown bullets), and a snippet quoting DELETED
    code must not anchor to a RIGHT-side line where similar text survives —
    "this was removed" pinned to code that still exists misleads the reviewer.
    """
    raw: list[str] = []
    plus_stripped: list[str] = []
    for line in snippet.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        raw.append(stripped)
        if stripped.startswith("+"):
            unmarked = stripped[1:].strip()
            if unmarked:
                plus_stripped.append(unmarked)
    variants = plus_stripped if plus_stripped_only else raw + plus_stripped
    if plus_stripped_only and not variants:
        variants = raw  # snippet had no '+' lines — fall back to raw content
    seen: set[str] = set()
    return [v for v in variants if not (v in seen or seen.add(v))]


def find_anchor(finding: Finding, files: list[FileDiff]) -> int | None:
    """The NEW-file line to anchor this finding to, or None (→ review body).

    Precedence (most to least verified):
    1. the finding's own line number, when its content matches the snippet
    2. a UNIQUE snippet match — among added lines first, then all commentable
       (an ambiguous match is never anchored: wrong placement misleads)
    3. the finding's line number, when it at least exists in the diff
    """
    file = next((f for f in files if f.path == finding.file), None)
    if file is None:
        return None
    lines = commentable_lines(file.patch)
    if not lines:
        return None
    snippet_lines = _snippet_variants(finding.snippet)

    claimed = finding.line if finding.line in lines else None
    if claimed is not None and snippet_lines:
        content = lines[claimed][0].strip()
        if any(s == content for s in snippet_lines):
            return claimed

    for pool in (
        {n: c for n, (c, added) in lines.items() if added},
        {n: c for n, (c, _) in lines.items()},
    ):
        for snippet_line in snippet_lines:
            matches = [n for n, content in pool.items() if content.strip() == snippet_line]
            if len(matches) == 1:
                return matches[0]

    return claimed


def demote_to_body(plan: ReviewPlan) -> str:
    """Body-only rendering of a plan whose inline anchors the platform
    rejected (e.g. the branch moved between analysis and posting).

    Lives in core so every provider shares one fallback rendering: whole
    comment blocks only (slicing could cut a fingerprint marker and break
    idempotency), untrusted paths escaped, size kept under the platform cap.
    """
    blocks = [
        plan.body,
        "---",
        "**Inline anchors were rejected by the platform (the PR may have been updated since analysis). Findings follow:**",
    ]
    budget = MAX_REVIEW_BODY_CHARS - sum(len(b) + 2 for b in blocks)
    for comment in plan.comments:
        block = f"`{_md(comment.path)}` line {comment.line}:\n{comment.body}"
        if len(block) + 2 > budget:
            blocks.append("*… remaining findings omitted for size — see the report artifact.*")
            break
        blocks.append(block)
        budget -= len(block) + 2
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# Plan building
# ---------------------------------------------------------------------------


def _comment_body(finding: Finding) -> str:
    badge = SEVERITY_BADGE.get(finding.severity.value, "")
    parts = [
        f"{badge} **{finding.severity.value.upper()}** ({finding.category.value} · {finding.agent}) — **{_md(finding.title)}**",
        "",
    ]
    if finding.snippet.strip():
        fence = _fence(finding.snippet)
        parts += [fence, finding.snippet.strip()[:600], fence]
    parts += [
        f"**Why it matters:** {_md(finding.explanation)}",
        "",
        f"**Suggested fix:** {_md(finding.recommendation)}",
    ]
    if finding.verification_reason:
        parts += ["", f"*Verification:* {_md(finding.verification_reason)}"]
    parts += ["", "*Posted by Release Assistant — advisory only.*"]
    # Truncate BEFORE appending the fingerprint: a cut-off marker would break
    # idempotency and re-post this finding on every run.
    marker = FINGERPRINT_MARKER.format(fp=fingerprint(finding))
    body = "\n".join(parts)[: MAX_INLINE_BODY_CHARS - len(marker) - 1]
    return f"{body}\n{marker}"


def _body_entry(finding: Finding, note: str = "") -> str:
    badge = SEVERITY_BADGE.get(finding.severity.value, "")
    suffix = f" *({note})*" if note else ""
    return (
        f"- {badge} **{finding.severity.value}** `{_md(finding.file)}`"
        + (f" line {int(finding.line)}" if finding.line else "")
        + f" — **{_md(finding.title)}**{suffix}\n"
        + f"  {_md(finding.explanation)} **Fix:** {_md(finding.recommendation)}\n"
        + f"  {FINGERPRINT_MARKER.format(fp=fingerprint(finding))}"
    )


def build_review_plan(
    report: Report,
    pr: PRData,
    cfg: PublisherConfig,
    already_posted: set[str] | None = None,
) -> tuple[ReviewPlan | None, int]:
    """Build the review to post, or (None, deduplicated) when nothing new
    meets the publishing bar. Deterministic; safe to call repeatedly."""
    already_posted = already_posted or set()
    min_rank = SEVERITY_ORDER[Severity(cfg.min_severity)]
    keep_verdicts = {Verdict.confirmed} | ({Verdict.uncertain} if cfg.include_uncertain else set())

    selected = [
        f
        for f in report.findings
        if f.verdict in keep_verdicts and SEVERITY_ORDER[f.severity] <= min_rank
    ]
    fresh = [f for f in selected if fingerprint(f) not in already_posted]
    deduplicated = len(selected) - len(fresh)
    if not fresh:
        return None, deduplicated

    fresh.sort(key=lambda f: (SEVERITY_ORDER[f.severity], -f.confidence))

    comments: list[InlineComment] = []
    body_findings: list[str] = []
    for finding in fresh:
        line = find_anchor(finding, pr.files)
        if line is not None and len(comments) < max(0, cfg.max_comments):
            comments.append(
                InlineComment(
                    path=finding.file,
                    line=line,
                    body=_comment_body(finding),
                    fingerprint=fingerprint(finding),
                )
            )
        elif line is not None:
            body_findings.append(_body_entry(finding, note="inline-comment cap reached"))
        else:
            body_findings.append(_body_entry(finding))

    event = "COMMENT"
    if cfg.request_changes_at is not None:
        escalate_rank = SEVERITY_ORDER[Severity(cfg.request_changes_at)]
        if any(
            f.verdict == Verdict.confirmed and SEVERITY_ORDER[f.severity] <= escalate_rank
            for f in fresh
        ):
            event = "REQUEST_CHANGES"

    badge = RISK_BADGE.get(report.risk_level, "⚪")
    lines = [
        f"## 🤖 Release Assistant review — {badge} Risk: **{report.risk_level.upper()}** ({report.risk_score}/100)",
        "",
        _md(report.summary),
        "",
    ]
    if comments:
        lines.append(f"{len(comments)} verified finding(s) are posted as inline comments on the exact diff lines.")
        lines.append("")
    listed = 0
    if body_findings:
        lines.append("**Findings that could not be anchored to a diff line:**")
        # Whole entries only: truncating mid-entry would cut a fingerprint
        # marker and break idempotency. Overflow stays in the report artifact.
        budget = MAX_REVIEW_BODY_CHARS - sum(len(l) + 1 for l in lines) - 500
        for entry in body_findings:
            if len(entry) + 1 > budget:
                lines.append(f"*… plus {len(body_findings) - listed} more finding(s) — see the report artifact.*")
                break
            lines.append(entry)
            budget -= len(entry) + 1
            listed += 1
        lines.append("")
    if deduplicated:
        lines.append(f"*{deduplicated} previously posted finding(s) were not re-posted.*")
        lines.append("")
    lines.append("*Advisory only — a human makes the merge decision.*")

    plan = ReviewPlan(body="\n".join(lines), event=event, comments=comments, body_findings=listed)
    return plan, deduplicated
