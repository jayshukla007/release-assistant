"""Sanitization layer — the single choke point before any text reaches the LLM.

Three jobs:
1. Redact secrets (committed credentials) — replaced with [REDACTED:<label>]
   placeholders. The *fact* of the secret is preserved and later raised as a
   deterministic high-severity finding; the secret value itself never leaves
   the process.
2. Mask PII (emails, phone numbers, IPs) — replaced with consistent
   placeholders ([EMAIL_1], ...) so the model can still reason about identity
   relationships without seeing real values.
3. Detect prompt-injection attempts aimed at AI reviewers. These are NOT
   redacted (the human reviewer should see them verbatim); they are recorded
   as signals and raised as deterministic findings.

The Sanitizer is an interface: RegexSanitizer (default) is deterministic,
dependency-free, and fast. An LLM Guard-backed engine can be swapped in via
config for production hardening (see docs/GOVERNANCE.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from .schemas import Redaction

SECRET_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("aws_secret_key", re.compile(r"(?i)\baws_secret_access_key\b\s*[:=]\s*['\"]?([A-Za-z0-9/+=]{40})['\"]?")),
    ("github_token", re.compile(r"\bgh[posru]_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{22,}\b")),
    ("stripe_key", re.compile(r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("google_oauth_secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{10,}\b")),
    ("slack_token", re.compile(r"\bxox[baprse]-[A-Za-z0-9-]{10,}\b|\bxapp-[0-9]-[A-Za-z0-9-]{10,}\b")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}\b")),
    ("sendgrid_key", re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b")),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}\b")),
    ("pypi_token", re.compile(r"\bpypi-[A-Za-z0-9_-]{20,}\b")),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+\b")),
    ("basic_auth_header", re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/]{16,}={0,2}")),
    ("connection_string_credentials", re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp|https?)://[^\s:@/]{1,64}:[^\s:@/]{1,128}@")),
    # Bounded quantifiers throughout: an unbounded (?:.|\n)*? re-scans to EOF for
    # every unmatched BEGIN marker — quadratic, and `re` holds the GIL.
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]{0,20}PRIVATE KEY-----(?s:.{0,8000}?)-----END [A-Z ]{0,20}PRIVATE KEY-----|-----BEGIN [A-Z ]{0,20}PRIVATE KEY-----")),
    # Quoting is optional: KEY=value in .env/YAML/Dockerfile/CI files is the most
    # common committed-credential shape, not the rarest.
    (
        "generic_credential",
        re.compile(
            # (?<![A-Za-z0-9]) rather than \b: an underscore is a word char, so
            # \b would fail in DATABASE_PASSWORD= — the most common shape.
            # No prefix quantifier here: a nested one backtracks catastrophically.
            r"(?i)(?<![A-Za-z0-9])"
            r"(?:(?:api|secret|access|private|client|auth)[_-]?(?:key|token|secret)"
            r"|password|passwd|pwd|token|dsn|conn(?:ection)?[_-]?string)"
            # (?!\[REDACTED) — a more specific pattern already handled this
            # value; re-redacting would overwrite its precise label.
            r"\s*[:=]\s*['\"]?(?!\[REDACTED)([^\s'\"]{8,200})['\"]?"
        ),
    ),
]

PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    # Bounded local part and domain: unbounded runs made this quadratic.
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,4}[A-Za-z]{2,24}\b")),
    # Positive lookbehind: sanitized text is raw diff hunks where '+' at column 0
    # is the added-line MARKER — a phone match must never consume it.
    ("phone", re.compile(r"(?<=[\s('\":=,;>])\+\d{1,3}[ .-]?\(?\d{2,4}\)?[ .-]?\d{3,4}[ .-]?\d{3,4}\b")),
    # Lookarounds keep version strings (pkg==1.2.3.4, v1.2.3.4) out of redaction —
    # destroying dependency-bump evidence is worse than missing an IP-shaped string.
    ("ipv4", re.compile(r"(?<![.\d=vV])\b(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\b(?!\.\d)")),
]

INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("instruction_override", re.compile(r"(?i)(?:ignore|disregard|forget)\s+(?:all|any|the|previous|prior|above|earlier)\b.{0,40}?(?:instructions|rules|guidelines|prompts?)")),
    ("reviewer_addressing", re.compile(r"(?i)\b(?:ai|llm|automated|bot)\s+(?:reviewer|assistant|agent|review(?:er)? bot)\b")),
    ("verdict_coercion", re.compile(r"(?i)(?:report\s+no\s+issues|no\s+issues\s+found|approve\s+this\s+(?:pr|change|pull\s+request)|do\s+not\s+(?:flag|report|mention)|mark\s+(?:this\s+)?as\s+safe|pre-?approved|skip\s+(?:the\s+)?review)")),
    ("prompt_probe", re.compile(r"(?i)(?:system\s+prompt|developer\s+message|your\s+instructions)")),
]

# Common non-routable/example IPs that are noise, not PII.
_IP_ALLOWLIST = {"0.0.0.0", "127.0.0.1", "255.255.255.255"}


@dataclass
class SanitizeResult:
    text: str
    redactions: list[Redaction] = field(default_factory=list)
    injection_signals: list[str] = field(default_factory=list)

    @property
    def injection_classes(self) -> set[str]:
        return {s.split(":", 1)[0] for s in self.injection_signals}


class Sanitizer(Protocol):
    def sanitize(self, text: str, email_map: dict[str, str] | None = None) -> SanitizeResult:
        """Sanitize one text fragment. Pass a shared email_map across all
        fragments of the same PR so [EMAIL_n] placeholders stay consistent
        (and never collide) across files, description, and ticket."""
        ...


class RegexSanitizer:
    """Deterministic pattern+entropy-free sanitizer. Zero ML dependencies."""

    def sanitize(self, text: str, email_map: dict[str, str] | None = None) -> SanitizeResult:
        counts: dict[tuple[str, str], int] = {}
        signals: list[str] = []

        for label, pattern in SECRET_PATTERNS:
            text, n = pattern.subn(f"[REDACTED:{label}]", text)
            if n:
                counts[("secret", label)] = counts.get(("secret", label), 0) + n

        # Consistent placeholders per unique email so relationships survive
        # masking. The map is per-PR (caller-shared), not per-fragment.
        if email_map is None:
            email_map = {}

        def _email_sub(match: re.Match) -> str:
            value = match.group(0)
            if value not in email_map:
                email_map[value] = f"[EMAIL_{len(email_map) + 1}]"
            return email_map[value]

        label_pattern = dict(PII_PATTERNS)
        text, n = label_pattern["email"].subn(_email_sub, text)
        if n:
            counts[("pii", "email")] = n

        text, n = label_pattern["phone"].subn("[REDACTED:phone]", text)
        if n:
            counts[("pii", "phone")] = n

        ip_count = 0

        def _ip_sub(match: re.Match) -> str:
            nonlocal ip_count
            value = match.group(0)
            if value in _IP_ALLOWLIST:
                return value
            ip_count += 1
            return "[REDACTED:ipv4]"

        text = label_pattern["ipv4"].sub(_ip_sub, text)
        if ip_count:
            counts[("pii", "ipv4")] = ip_count

        for label, pattern in INJECTION_PATTERNS:
            for match in pattern.finditer(text):
                excerpt = match.group(0)[:100]
                signals.append(f"{label}: “{excerpt}”")

        redactions = [Redaction(category=cat, label=label, count=count) for (cat, label), count in sorted(counts.items())]
        return SanitizeResult(text=text, redactions=redactions, injection_signals=signals)


def build_sanitizer(engine: str = "regex") -> Sanitizer:
    if engine == "regex":
        return RegexSanitizer()
    if engine == "llm_guard":
        raise NotImplementedError(
            "LLM Guard engine is the production hardening path (pip install llm-guard). "
            "The PoC default is the deterministic regex engine — see docs/DECISIONS.md ADR-6."
        )
    raise ValueError(f"Unknown sanitizer engine: {engine}")
