"""Configuration loading.

Precedence: config.yaml (if present) over code defaults. Secrets come only
from environment variables — never from config files.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, field_validator


class LLMConfig(BaseModel):
    provider: str = "google_genai"
    model: str = "gemini-2.5-flash"
    api_key_env: str = "GEMINI_API_KEY"
    temperature: float = 0.1
    max_concurrency: int = 1
    max_retries: int = 6


DEFAULT_DENY_PATHS = [
    ".env*", "*.env", "*.env.*", "**/.env*",
    "**/secrets/**", "secret*.y*ml", "**/*secrets*.y*ml",
    "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.p8",
    "**/id_rsa*", "**/id_dsa*", "**/id_ecdsa*", "**/id_ed25519*",
    "**/credentials*", "**/*service-account*", "*.tfstate", "*.tfstate.*",
    ".npmrc", ".netrc", "**/.npmrc", "**/.netrc",
]


class SanitizerConfig(BaseModel):
    engine: str = "regex"
    deny_paths: list[str] = DEFAULT_DENY_PATHS


class ScoringConfig(BaseModel):
    weights: dict[str, int] = {"blocker": 40, "high": 25, "medium": 10, "low": 4, "info": 1}
    uncertain_factor: float = 0.5
    levels: dict[str, int] = {"low": 10, "medium": 30, "high": 60}


class PublisherConfig(BaseModel):
    """Inline PR review publishing (line-anchored comments for verified findings).

    Accuracy defaults are deliberately conservative: only verifier-CONFIRMED
    findings at high severity or above are posted inline, and the review event
    is always COMMENT (advisory-only) unless request_changes_at is set.
    """

    enabled: bool = False  # auto-publish switch for the webhook server; CLI uses --post-review
    min_severity: str = "high"  # inline-comment threshold (blocker|high|medium|low|info)
    include_uncertain: bool = False  # False = confirmed findings only
    max_comments: int = 20  # inline cap; overflow findings go into the review body
    request_changes_at: str | None = None  # severity that escalates the event; None = always COMMENT

    # Severities are validated HERE, at config load, so a typo fails the run at
    # startup — the publish step itself must never raise (it degrades to a
    # recorded Publication instead).
    @field_validator("min_severity", "request_changes_at")
    @classmethod
    def _known_severity(cls, value: str | None) -> str | None:
        allowed = {"blocker", "high", "medium", "low", "info"}
        if value is not None and value not in allowed:
            raise ValueError(f"unknown severity {value!r} (expected one of {sorted(allowed)})")
        return value


DEFAULT_PRICING: dict[str, dict[str, float]] = {
    "gemini-2.5-flash": {"input": 0.30, "output": 2.50},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},
}


class AppConfig(BaseModel):
    llm: LLMConfig = LLMConfig()
    pricing: dict[str, dict[str, float]] = DEFAULT_PRICING
    sanitizer: SanitizerConfig = SanitizerConfig()
    scoring: ScoringConfig = ScoringConfig()
    publisher: PublisherConfig = PublisherConfig()


def _untrusted_cwd() -> bool:
    """True when the working directory is an analyzed checkout (CI), so
    config.yaml/.env there are attacker-supplied and must be ignored.

    Without this, a PR could ship a config.yaml that empties deny_paths, zeroes
    the scoring weights, or points tracing at an attacker's host.
    """
    return os.environ.get("RELEASE_ASSISTANT_UNTRUSTED_CWD") == "1" or os.environ.get("GITHUB_ACTIONS") == "true"


def load_dotenv(path: Path | None = None) -> None:
    """Tiny .env loader (no extra dependency). Existing env vars win."""
    if path is None and _untrusted_cwd():
        return
    env_file = path or Path.cwd() / ".env"
    if not env_file.is_file():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value


def load_config(path: str | Path | None = None) -> AppConfig:
    load_dotenv()
    if path is not None and not Path(path).is_file():
        # An explicitly requested config that doesn't exist must fail loudly —
        # silently running with defaults would ignore the user's tuned settings.
        raise FileNotFoundError(f"config file not found: {path}")
    if path:
        candidates = [Path(path)]
    elif _untrusted_cwd():
        # Packaged config only — never the analyzed checkout's.
        candidates = [Path(__file__).parent.parent / "config.yaml"]
    else:
        candidates = [Path.cwd() / "config.yaml", Path(__file__).parent.parent / "config.yaml"]
    for candidate in candidates:
        if candidate.is_file():
            data = yaml.safe_load(candidate.read_text()) or {}
            return AppConfig.model_validate(data)
    return AppConfig()
