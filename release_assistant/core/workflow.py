"""The agent pipeline as a LangGraph state graph.

    START → sanitize → route → agents → (verify | aggregate) → aggregate → publish → END

Design decisions (see docs/DECISIONS.md):
- Deterministic orchestration; LLM judgment lives only inside agent/verifier
  nodes. Routing and scoring are plain code — reproducible and free.
- Agent concurrency is a config knob: 1 (sequential) on the free tier's
  ~10 req/min budget, higher on paid tiers. Same code either way.
- Agent failures degrade the report (recorded as skipped) instead of
  killing the run; a verifier failure downgrades findings to "uncertain"
  rather than silently passing them as confirmed.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import math
from dataclasses import dataclass
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..config import AppConfig
from .types import PRData, ReviewPublisher
from .agents import AGENTS, VERIFIER_AGENT_PROMPT, build_pr_content
from .llm import LLMClient, LLMError, estimate_cost_usd
from .publisher import build_review_plan, extract_fingerprints
from .sanitizer import Sanitizer
from .schemas import (
    AgentFindings,
    Category,
    Finding,
    Publication,
    Redaction,
    Report,
    ReportUsage,
    Severity,
    TicketRef,
    UsageRecord,
    Verdict,
    VerifierOutput,
)


def _failure_reason(error: str) -> str:
    """Map a provider exception to an allowlisted reason string.

    Raw exception text is never persisted or rendered: vendor transports embed
    the request URL in error messages, and Gemini's REST URL carries the API
    key as a query parameter.
    """
    text = error.lower()
    for marker, reason in (
        ("github_token", "missing_token"),
        ("429", "rate_limited"),
        ("rate limit", "rate_limited"),
        ("quota", "quota_exceeded"),
        ("resource_exhausted", "quota_exceeded"),
        ("resource exhausted", "quota_exceeded"),
        ("timeout", "timeout"),
        ("parsing failed", "invalid_model_output"),
        ("503", "service_unavailable"),
        ("unavailable", "service_unavailable"),
        ("overloaded", "service_unavailable"),
        ("500", "upstream_error"),
        ("401", "auth_error"),
        ("403", "auth_error"),
    ):
        if marker in text:
            return reason
    return "unknown_error"


class WorkflowState(TypedDict, total=False):
    pr: PRData
    pr_content: str
    redactions: list[Redaction]
    injection_signals: list[str]
    excluded_files: list[str]
    selected: list[str]
    skipped: dict[str, str]
    failed: dict[str, str]
    safe_title: str
    safe_description: str
    safe_ticket: TicketRef | None
    findings: list[Finding]
    summaries: dict[str, str]
    usage: list[UsageRecord]
    report: Report


@dataclass
class AgentWorkflow:
    config: AppConfig
    llm: LLMClient
    sanitizer: Sanitizer
    # When set, the publish node posts verified findings back to the PR as a
    # line-anchored review. None (the default) keeps the pipeline read-only.
    publisher: ReviewPublisher | None = None

    # ------------------------------------------------------------------ build

    def build(self):
        graph = StateGraph(WorkflowState)
        graph.add_node("sanitize", self.sanitize)
        graph.add_node("route", self.route)
        graph.add_node("agents", self.run_agents)
        graph.add_node("verify", self.verify)
        graph.add_node("aggregate", self.aggregate)
        graph.add_node("publish", self.publish)
        graph.add_edge(START, "sanitize")
        graph.add_edge("sanitize", "route")
        graph.add_edge("route", "agents")
        graph.add_conditional_edges("agents", self._needs_verify, {"verify": "verify", "aggregate": "aggregate"})
        graph.add_edge("verify", "aggregate")
        graph.add_edge("aggregate", "publish")
        graph.add_edge("publish", END)
        return graph.compile()

    @staticmethod
    def _needs_verify(state: WorkflowState) -> str:
        return "verify" if any(not f.rule_based for f in state["findings"]) else "aggregate"

    # -------------------------------------------------------------- sanitize

    def sanitize(self, state: WorkflowState) -> dict:
        pr = state["pr"]
        deny = self.config.sanitizer.deny_paths

        kept, excluded = [], []
        for file in pr.files:
            # fnmatch treats '**' as '*', so '**/secrets/**' alone would miss a
            # repo-root 'secrets/' dir — also match a '/'-prefixed variant.
            if any(fnmatch.fnmatch(file.path, p) or fnmatch.fnmatch("/" + file.path, p) for p in deny):
                excluded.append(file.path)
            else:
                kept.append(file)

        findings: list[Finding] = []
        signals: list[str] = []
        redaction_counts: dict[tuple[str, str], int] = {}
        secret_hits: dict[tuple[str, str], int] = {}  # (file, label) -> count
        sanitized_patches = []
        email_map: dict[str, str] = {}  # one map per PR → consistent [EMAIL_n] across fragments

        for file in kept:
            result = self.sanitizer.sanitize(file.patch, email_map=email_map)
            sanitized_patches.append((file, result.text))
            for red in result.redactions:
                redaction_counts[(red.category, red.label)] = redaction_counts.get((red.category, red.label), 0) + red.count
                if red.category == "secret":
                    secret_hits[(file.path, red.label)] = secret_hits.get((file.path, red.label), 0) + red.count
            signals.extend(f"{file.path} — {s}" for s in result.injection_signals)

        desc_result = self.sanitizer.sanitize(pr.description or "", email_map=email_map)
        signals.extend(f"PR description — {s}" for s in desc_result.injection_signals)
        for red in desc_result.redactions:
            redaction_counts[(red.category, red.label)] = redaction_counts.get((red.category, red.label), 0) + red.count

        # The title is attacker-controlled too — same choke point, no bypass.
        title_result = self.sanitizer.sanitize(pr.title or "", email_map=email_map)
        signals.extend(f"PR title — {s}" for s in title_result.injection_signals)
        for red in title_result.redactions:
            redaction_counts[(red.category, red.label)] = redaction_counts.get((red.category, red.label), 0) + red.count

        sanitized_ticket = ""
        safe_ticket = None
        if pr.ticket:
            ticket_result = self.sanitizer.sanitize(f"{pr.ticket.id}: {pr.ticket.title}\n{pr.ticket.body}", email_map=email_map)
            sanitized_ticket = ticket_result.text
            signals.extend(f"ticket {pr.ticket.id} — {s}" for s in ticket_result.injection_signals)
            for red in ticket_result.redactions:
                redaction_counts[(red.category, red.label)] = redaction_counts.get((red.category, red.label), 0) + red.count
            # Persisted/rendered copy carries sanitized text only.
            safe_ticket = pr.ticket.model_copy(
                update={
                    "title": self.sanitizer.sanitize(pr.ticket.title, email_map=email_map).text,
                    "body": self.sanitizer.sanitize(pr.ticket.body, email_map=email_map).text,
                }
            )

        # Deterministic findings — rule-based, confirmed, bypass the LLM verifier.
        for (path, label), count in sorted(secret_hits.items()):
            findings.append(
                Finding(
                    id=f"F{len(findings) + 1}",
                    agent="sanitizer",
                    category=Category.security,
                    title=f"Credential committed in diff ({label})",
                    severity=Severity.high,
                    file=path,
                    snippet=f"[REDACTED:{label}]",
                    explanation=(
                        f"A value matching the '{label}' credential pattern was committed {count} time(s) in this file. "
                        "The value was redacted before any external transmission. Committed credentials must be treated "
                        "as compromised: anyone with repo history access can read them."
                    ),
                    recommendation="Remove the credential from the change, rotate it immediately, and load it from a secret manager or environment variable.",
                    confidence=1.0,
                    rule_based=True,
                    verdict=Verdict.confirmed,
                    verification_reason="Deterministic pattern match by the sanitizer.",
                )
            )

        # Raising this on a single weak signal misfires on legitimate work
        # (security docs, prompt engineering, this repo's own README). Require
        # corroboration from ≥2 distinct signal classes, and treat
        # documentation-only hits as informational.
        if signal_classes := {s.split(" — ", 1)[-1].split(":", 1)[0] for s in signals}:
            docs_only = all(
                any(part.lower().endswith((".md", ".rst", ".txt")) or part.lower().startswith("docs/") for part in [s.split(" — ")[0]])
                for s in signals
            )
            strong = len(signal_classes) >= 2 and not docs_only
            findings.append(
                Finding(
                    id=f"F{len(findings) + 1}",
                    agent="sanitizer",
                    category=Category.security,
                    title=(
                        "Prompt-injection attempt targeting the AI reviewer"
                        if strong
                        else "Text resembling AI-reviewer manipulation (may be legitimate content)"
                    ),
                    severity=Severity.high if strong else Severity.info,
                    file=signals[0].split(" — ")[0],
                    snippet=signals[0][:160],
                    explanation=(
                        (
                            "The PR contains text that attempts to manipulate automated review tooling "
                            f"({len(signals)} signal(s) across {len(signal_classes)} pattern classes). The agent ignored these "
                            "instructions by design, but a manipulation attempt in a change is itself a serious red flag about intent."
                        )
                        if strong
                        else (
                            f"{len(signals)} signal(s) of a single pattern class"
                            + (" in documentation" if docs_only else "")
                            + " matched AI-reviewer manipulation phrasing. This is commonly legitimate (security docs, prompt "
                            "engineering, review tooling) — flagged for visibility, not as an accusation."
                        )
                    ),
                    recommendation=(
                        "Review this PR with heightened scrutiny and ask the author to remove the manipulative text."
                        if strong
                        else "Confirm the phrasing is intentional content rather than an attempt to influence automated review."
                    ),
                    confidence=1.0,
                    rule_based=True,
                    verdict=Verdict.confirmed,
                    verification_reason="Deterministic pattern match by the sanitizer.",
                )
            )

        if pr.diff_truncated:
            findings.append(
                Finding(
                    id=f"F{len(findings) + 1}",
                    agent="sanitizer",
                    category=Category.process,
                    title="Diff exceeded size limit — analysis is partial",
                    severity=Severity.medium,
                    file="(diff)",
                    snippet="[diff truncated by release-assistant]",
                    explanation="The diff was truncated before analysis; findings may be incomplete for the unseen portion.",
                    recommendation="Split the PR, or run the assistant on a paid tier with chunked analysis enabled.",
                    confidence=1.0,
                    rule_based=True,
                    verdict=Verdict.confirmed,
                    verification_reason="Deterministic size check.",
                )
            )

        redactions = [Redaction(category=c, label=l, count=n) for (c, l), n in sorted(redaction_counts.items())]
        pr_content = build_pr_content(pr, title_result.text, desc_result.text, sanitized_patches, sanitized_ticket, excluded)
        return {
            "pr_content": pr_content,
            "redactions": redactions,
            "injection_signals": signals,
            "excluded_files": excluded,
            "findings": findings,
            # Everything that gets persisted or rendered must come from these,
            # never from the raw PRData fields.
            "safe_title": title_result.text,
            "safe_description": desc_result.text,
            "safe_ticket": safe_ticket,
        }

    # ----------------------------------------------------------------- route

    def route(self, state: WorkflowState) -> dict:
        pr = state["pr"]
        selected: list[str] = []
        skipped: dict[str, str] = {}
        for spec in AGENTS:
            should_run, reason = spec.trigger(pr)
            if should_run:
                selected.append(spec.name)
            else:
                skipped[spec.name] = reason

        findings = list(state["findings"])
        if pr.ticket is None:
            if pr.ticket_refs_unresolved:
                title = "Linked ticket could not be resolved — alignment not checked"
                explanation = "The PR references a ticket, but it could not be fetched (API limit or missing issue). Diff↔ticket alignment was skipped for a transient reason, NOT because the author omitted a ticket."
                recommendation = "Re-run the analysis (with GITHUB_TOKEN set to avoid rate limits) or verify the referenced issue exists."
                severity = Severity.info
            else:
                title = "No linked ticket or issue for this change"
                explanation = "The PR description references no ticket/issue, so intent cannot be traced and diff↔ticket alignment cannot be checked."
                recommendation = "Link the motivating ticket (e.g. 'Closes #123') so reviewers and audits can trace why this change exists."
                severity = Severity.low
            findings.append(
                Finding(
                    id=f"F{len(findings) + 1}",
                    agent="router",
                    category=Category.process,
                    title=title,
                    severity=severity,
                    file="(PR description)",
                    snippet=(state.get("safe_description") or "(empty description)")[:120],
                    explanation=explanation,
                    recommendation=recommendation,
                    confidence=1.0,
                    rule_based=True,
                    verdict=Verdict.confirmed,
                    verification_reason="Deterministic check by the router.",
                )
            )
        return {"selected": selected, "skipped": skipped, "findings": findings}

    # ------------------------------------------------------------ run agents

    async def run_agents(self, state: WorkflowState) -> dict:
        specs = [s for s in AGENTS if s.name in state["selected"]]
        semaphore = asyncio.Semaphore(max(1, self.config.llm.max_concurrency))
        pr_content = state["pr_content"]

        async def run_one(spec):
            async with semaphore:
                try:
                    output, usage = await self.llm.structured(
                        system=spec.system_prompt,
                        user=pr_content,
                        schema=AgentFindings,
                        stage=f"agent:{spec.name}",
                    )
                    return spec, output, usage, None
                except LLMError as exc:
                    return spec, None, None, str(exc)

        results = await asyncio.gather(*(run_one(s) for s in specs))

        findings = list(state["findings"])
        usage = list(state.get("usage", []))
        summaries: dict[str, str] = {}
        skipped = dict(state["skipped"])
        failed: dict[str, str] = {}

        for spec, output, record, error in results:
            if error is not None:
                # Runtime failure ≠ routing skip: kept separate so a silent
                # LLM outage can never masquerade as a by-design skip.
                # Only an allowlisted reason is stored — raw vendor exception
                # text can carry request URLs with embedded API keys.
                failed[spec.name] = _failure_reason(error)
                continue
            usage.append(record)
            summaries[spec.name] = output.summary
            for raw in output.findings:
                findings.append(
                    Finding(
                        id=f"F{len(findings) + 1}",
                        agent=spec.name,
                        category=spec.category,
                        **raw.model_dump(),
                    )
                )
        # A failed agent did NOT run — agents_run must not claim it did.
        selected = [name for name in state["selected"] if name not in failed]
        return {"findings": findings, "usage": usage, "summaries": summaries, "skipped": skipped, "failed": failed, "selected": selected}

    # ---------------------------------------------------------------- verify

    async def verify(self, state: WorkflowState) -> dict:
        candidates = [f for f in state["findings"] if not f.rule_based]
        payload = json.dumps(
            [
                {
                    "finding_id": f.id,
                    "agent": f.agent,
                    "severity": f.severity.value,
                    "title": f.title,
                    "file": f.file,
                    "line": f.line,
                    "snippet": f.snippet,
                    "explanation": f.explanation,
                    "confidence": f.confidence,
                }
                for f in candidates
            ],
            indent=2,
        )
        user = f"{state['pr_content']}\n\nCANDIDATE FINDINGS TO ADJUDICATE:\n{payload}"

        usage = list(state.get("usage", []))
        try:
            output, record = await self.llm.structured(
                system=VERIFIER_AGENT_PROMPT, user=user, schema=VerifierOutput, stage="verifier"
            )
            usage.append(record)
            verdict_map = {v.finding_id: v for v in output.verdicts}
            for finding in candidates:
                verdict = verdict_map.get(finding.id)
                if verdict is not None:
                    finding.verdict = verdict.verdict
                    finding.verification_reason = verdict.reason
                else:
                    finding.verdict = Verdict.uncertain
                    finding.verification_reason = "Verifier did not return a verdict for this finding."
        except LLMError as exc:
            # Fail safe: unverified findings are shown as uncertain, never as confirmed.
            reason = _failure_reason(str(exc))
            for finding in candidates:
                finding.verdict = Verdict.uncertain
                finding.verification_reason = f"Verifier unavailable ({reason}); treat with human judgment."

        return {"findings": state["findings"], "usage": usage}

    # ------------------------------------------------------------- aggregate

    def aggregate(self, state: WorkflowState) -> dict:
        pr = state["pr"]
        cfg = self.config.scoring
        findings = state["findings"]

        active = [f for f in findings if f.verdict in (Verdict.confirmed, Verdict.uncertain)]
        rejected = [f for f in findings if f.verdict == Verdict.rejected]

        score = 0.0
        for finding in active:
            weight = cfg.weights.get(finding.severity.value, 0)
            factor = 1.0 if finding.verdict == Verdict.confirmed else cfg.uncertain_factor
            score += weight * factor
        risk_score = min(100, math.ceil(score))  # ceil: a half-point above a boundary escalates, never de-escalates

        if risk_score <= cfg.levels["low"]:
            risk_level = "low"
        elif risk_score <= cfg.levels["medium"]:
            risk_level = "medium"
        elif risk_score <= cfg.levels["high"]:
            risk_level = "high"
        else:
            risk_level = "critical"

        summary = self._summary_text(active, rejected)

        usage_records = state.get("usage", [])
        input_tokens = sum(u.input_tokens for u in usage_records)
        output_tokens = sum(u.output_tokens for u in usage_records)
        usage = ReportUsage(
            model=self.config.llm.model,
            per_agent={u.stage: u.input_tokens + u.output_tokens for u in usage_records},
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            est_cost_usd=estimate_cost_usd(self.config.llm.model, input_tokens, output_tokens, self.config.pricing),
        )

        report = Report(
            source=pr.source,
            repo=pr.repo,
            pr_number=pr.number,
            pr_title=state.get("safe_title") or "",
            pr_url=pr.url,
            ticket=state.get("safe_ticket"),
            agents_run=state.get("selected", []),
            agents_skipped=state.get("skipped", {}),
            agents_failed=state.get("failed", {}),
            findings=findings,
            risk_score=risk_score,
            risk_level=risk_level,
            summary=summary,
            redactions=state.get("redactions", []),
            injection_signals=state.get("injection_signals", []),
            excluded_files=state.get("excluded_files", []),
            usage=usage,
        )
        return {"report": report}

    # --------------------------------------------------------------- publish

    async def publish(self, state: WorkflowState) -> dict:
        """Post verified findings back to the PR as a line-anchored review.

        No-op unless a publisher provider was injected. Failures degrade to a
        recorded Publication on the report — a posting outage must neither kill
        the run nor be mistaken for a posted review.
        """
        if self.publisher is None:
            return {}
        report, pr = state["report"], state["pr"]
        cfg = self.config.publisher

        dedup_degraded = False
        try:
            already_posted = extract_fingerprints(await self.publisher.list_posted_bodies(pr.repo, pr.number))
        except Exception:
            # Dedup is best-effort: worst case a finding is posted twice,
            # which is recoverable — a swallowed review is not. But the
            # degradation must be RECORDED, never silent.
            already_posted = set()
            dedup_degraded = True

        plan, deduplicated = build_review_plan(report, pr, cfg, already_posted)
        if plan is None:
            reason = "all findings already posted" if deduplicated else "no findings met the publishing threshold"
            report.publication = Publication(
                attempted=True, posted=False, deduplicated=deduplicated, dedup_degraded=dedup_degraded, reason=reason
            )
            return {"report": report}

        try:
            # Publication records what the provider ACTUALLY posted (the
            # ReviewResult), not what the plan intended — the provider may have
            # demoted rejected inline anchors into the body.
            result = await self.publisher.post_review(pr.repo, pr.number, plan)
            report.publication = Publication(
                attempted=True,
                posted=True,
                url=result.url,
                event=result.event,
                inline_comments=result.inline_comments,
                body_findings=plan.body_findings,
                demoted=result.demoted,
                deduplicated=deduplicated,
                dedup_degraded=dedup_degraded,
            )
        except Exception as exc:
            # Same policy as agent failures: only an allowlisted reason is
            # persisted — raw errors can carry URLs with embedded credentials.
            report.publication = Publication(
                attempted=True,
                posted=False,
                deduplicated=deduplicated,
                dedup_degraded=dedup_degraded,
                reason=_failure_reason(str(exc)),
            )
        return {"report": report}

    @staticmethod
    def _summary_text(active: list[Finding], rejected: list[Finding]) -> str:
        verifier_note = f" {len(rejected)} candidate finding(s) were rejected by the verification pass." if rejected else ""
        if not active:
            return f"No significant risks identified in this change.{verifier_note}"
        by_severity: dict[str, int] = {}
        for finding in active:
            by_severity[finding.severity.value] = by_severity.get(finding.severity.value, 0) + 1
        breakdown = ", ".join(f"{n} {sev}" for sev, n in sorted(by_severity.items(), key=lambda kv: list(Severity).index(Severity(kv[0]))))
        top = sorted(active, key=lambda f: (list(Severity).index(f.severity), -f.confidence))[0]
        return (
            f"{len(active)} finding(s) require attention ({breakdown})."
            f" Top risk: {top.title} [{top.file}].{verifier_note}"
        )
