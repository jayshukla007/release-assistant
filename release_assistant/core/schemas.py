"""Data contracts for the whole system.

The Report JSON produced here is the single source of truth: the PR comment,
the terminal output, the dashboard, and the eval harness are all renderings
of this structure.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field


class Severity(str, Enum):
    blocker = "blocker"
    high = "high"
    medium = "medium"
    low = "low"
    info = "info"


SEVERITY_ORDER = {s: i for i, s in enumerate(Severity)}  # blocker first


class Category(str, Enum):
    correctness = "correctness"
    security = "security"
    testing = "testing"
    breaking_change = "breaking_change"
    migration = "migration"
    alignment = "alignment"
    process = "process"


class Verdict(str, Enum):
    confirmed = "confirmed"
    rejected = "rejected"
    uncertain = "uncertain"


class RawFinding(BaseModel):
    """What an agent LLM call must return for each issue it finds."""

    title: str = Field(description="One-line statement of the defect, specific and concrete")
    severity: Severity
    file: str = Field(description="File path exactly as it appears in the diff")
    line: int | None = Field(default=None, description="Line number in the NEW file version, if identifiable")
    snippet: str = Field(description="Short verbatim quote from the diff that evidences this finding")
    explanation: str = Field(description="Why this is a problem: concrete failure scenario, not a style opinion")
    recommendation: str = Field(description="Specific, actionable fix")
    confidence: float = Field(ge=0.0, le=1.0, description="How certain you are this is a real issue (0-1)")


class AgentFindings(BaseModel):
    findings: list[RawFinding] = Field(default_factory=list, description="Empty list when the change is clean — do not invent issues")
    summary: str = Field(description="One sentence: overall assessment from this agent's perspective")


class Finding(RawFinding):
    """A RawFinding enriched with provenance and verification state."""

    id: str
    agent: str
    category: Category
    verdict: Verdict | None = None
    verification_reason: str | None = None
    rule_based: bool = False  # deterministic findings (secret/injection/no-ticket) bypass the LLM verifier


class VerdictItem(BaseModel):
    finding_id: str = Field(description="The id of the finding being adjudicated")
    verdict: Verdict
    reason: str = Field(description="One sentence justifying the verdict")


class VerifierOutput(BaseModel):
    verdicts: list[VerdictItem]


class UsageRecord(BaseModel):
    stage: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


class Redaction(BaseModel):
    category: str  # secret | pii
    label: str  # e.g. aws_access_key, email
    count: int


class TicketRef(BaseModel):
    id: str
    title: str = ""
    body: str = ""
    url: str | None = None


class Publication(BaseModel):
    """Outcome of the publish step — recorded on the report so a silent posting
    failure can never masquerade as a posted review."""

    attempted: bool = False
    posted: bool = False
    url: str | None = None
    event: str | None = None  # COMMENT | REQUEST_CHANGES
    inline_comments: int = 0  # findings anchored to diff lines (as ACTUALLY posted)
    body_findings: int = 0  # findings that could not be anchored (listed in the review body)
    demoted: bool = False  # platform rejected the inline anchors; posted body-only instead
    deduplicated: int = 0  # findings skipped because an identical comment already exists
    dedup_degraded: bool = False  # existing-comment listing failed; duplicates possible
    reason: str | None = None  # allowlisted reason when not posted


class ReportUsage(BaseModel):
    model: str
    per_agent: dict[str, int] = Field(default_factory=dict)  # "agent:<name>" | "verifier" -> total tokens
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    est_cost_usd: float = 0.0  # at paid-tier list prices; free tier actual cost is $0


class Report(BaseModel):
    schema_version: int = 1
    source: str  # github | fixture
    repo: str
    pr_number: int
    pr_title: str
    pr_url: str | None = None
    generated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))
    ticket: TicketRef | None = None
    agents_run: list[str] = Field(default_factory=list)
    agents_skipped: dict[str, str] = Field(default_factory=dict)  # name -> by-design routing reason
    agents_failed: dict[str, str] = Field(default_factory=dict)  # name -> runtime error (must be visible, alertable)
    findings: list[Finding] = Field(default_factory=list)  # every candidate, with verdicts
    risk_score: int = 0
    risk_level: str = "low"
    summary: str = ""
    redactions: list[Redaction] = Field(default_factory=list)
    injection_signals: list[str] = Field(default_factory=list)
    excluded_files: list[str] = Field(default_factory=list)  # matched sanitizer deny_paths
    usage: ReportUsage
    publication: Publication | None = None  # set only when the publish step ran

    @property
    def active_findings(self) -> list[Finding]:
        """Findings that survived verification (confirmed or uncertain)."""
        keep = (Verdict.confirmed, Verdict.uncertain)
        out = [f for f in self.findings if f.verdict in keep]
        return sorted(out, key=lambda f: (SEVERITY_ORDER[f.severity], -f.confidence))

    @property
    def rejected_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.verdict == Verdict.rejected]
