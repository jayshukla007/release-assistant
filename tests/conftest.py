from __future__ import annotations

import re
from pathlib import Path

import pytest

from release_assistant.core.schemas import (
    AnalyzerOutput,
    RawFinding,
    Severity,
    UsageRecord,
    Verdict,
    VerdictItem,
    VerifierOutput,
)

ROOT = Path(__file__).parent.parent
FIXTURES = ROOT / "demo" / "fixtures"


class FakeLLM:
    """Deterministic stand-in for the model: canned analyzer outputs, and a
    verifier that confirms every candidate (unless configured otherwise)."""

    def __init__(self, analyzer_outputs: dict[str, AnalyzerOutput] | None = None, verifier_verdict: Verdict = Verdict.confirmed):
        self.analyzer_outputs = analyzer_outputs or {}
        self.verifier_verdict = verifier_verdict
        self.calls: list[str] = []

    async def structured(self, *, system: str, user: str, schema, stage: str):
        self.calls.append(stage)
        usage = UsageRecord(stage=stage, model="fake-model", input_tokens=1000, output_tokens=200, latency_ms=5)
        if schema is AnalyzerOutput:
            name = stage.split(":", 1)[1]
            return self.analyzer_outputs.get(name, AnalyzerOutput(findings=[], summary="clean")), usage
        if schema is VerifierOutput:
            ids = re.findall(r'"finding_id":\s*"(F\d+)"', user)
            return VerifierOutput(
                verdicts=[VerdictItem(finding_id=i, verdict=self.verifier_verdict, reason="fake verifier") for i in ids]
            ), usage
        raise AssertionError(f"unexpected schema {schema}")


def make_finding(**overrides) -> RawFinding:
    defaults = dict(
        title="Example defect",
        severity=Severity.high,
        file="app/example.py",
        line=10,
        snippet="+ broken()",
        explanation="It breaks.",
        recommendation="Fix it.",
        confidence=0.9,
    )
    defaults.update(overrides)
    return RawFinding(**defaults)


@pytest.fixture
def fixtures_root() -> Path:
    return FIXTURES
