"""Webhook server — entry point 3 of 3, the deployed-service shape.

A thin FastAPI wrapper around the same pipeline: GitHub sends a pull_request
webhook, we analyze in the background and post the report as a PR comment.
Deploying this container to Cloud Run/Fargate is the Level-2 rollout story
(docs/IMPLEMENTATION_PLAN.md).

Security posture (this endpoint drives the operator's GitHub token and LLM
spend, so it is fail-closed by default):
- GITHUB_WEBHOOK_SECRET is REQUIRED. Without it the app refuses to serve
  /webhook at all — an open endpoint would let anyone make the bot read and
  comment on any repo its token can reach.
- Signatures are verified over raw bytes before the body is parsed.
- repo/PR identifiers are validated before they can reach any API path.
- Request bodies are size-capped.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
from collections import defaultdict

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

from .config import load_config
from .providers.github import GitHubProvider
from .service import analyze_pr, post_report, save_report

app = FastAPI(title="release-assistant", version="0.1.0")

ANALYZABLE_ACTIONS = {"opened", "synchronize", "reopened", "ready_for_review"}
MAX_BODY_BYTES = 2_000_000
REPO_RE = re.compile(r"^[A-Za-z0-9][\w.-]{0,99}/[A-Za-z0-9][\w.-]{0,99}$")


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "webhook_verification": bool(os.environ.get("GITHUB_WEBHOOK_SECRET"))}


def _verify_signature(body: bytes, signature: str | None) -> None:
    secret = os.environ.get("GITHUB_WEBHOOK_SECRET", "")
    if not secret:
        # Fail CLOSED. A missing secret is a deployment error, not "PoC mode".
        raise HTTPException(
            status_code=503,
            detail="GITHUB_WEBHOOK_SECRET is not configured; refusing unauthenticated webhooks. "
            "Set it to the same value configured in the GitHub webhook settings.",
        )
    if not signature:
        raise HTTPException(status_code=401, detail="missing signature")
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    # Compare bytes: comparing str raises TypeError on non-ASCII header values.
    if not hmac.compare_digest(expected.encode(), signature.encode("utf-8", "replace")):
        raise HTTPException(status_code=401, detail="bad signature")


def validate_repo(repo: str) -> str:
    """owner/name only — these values are interpolated into API paths, and
    httpx resolves '../', so an unvalidated value chooses the request target."""
    if not isinstance(repo, str) or not REPO_RE.match(repo):
        raise HTTPException(status_code=400, detail="invalid repository identifier")
    return repo


def validate_number(number: object) -> int:
    try:
        value = int(number)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="invalid PR number") from None
    if value <= 0:
        raise HTTPException(status_code=400, detail="invalid PR number")
    return value


# Serialize runs per PR: two rapid pushes (or a webhook re-delivery) would
# otherwise race the publish step's list-then-post dedup and double-post the
# review. In-process only — multi-replica deployments need a real queue, which
# is the documented Level-3 change (docs/IMPLEMENTATION_PLAN.md).
_pr_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


async def _analyze_and_post(repo: str, number: int) -> None:
    async with _pr_locks[f"{repo}#{number}"]:
        provider = GitHubProvider()
        config = load_config()
        # publisher.enabled additionally posts verified findings as line-anchored
        # review comments (idempotent across "synchronize" re-deliveries).
        report = await analyze_pr(provider, repo, number, config=config, publish_review=config.publisher.enabled)
        save_report(report)
        await post_report(provider, report)


@app.post("/webhook")
async def webhook(request: Request, background: BackgroundTasks) -> dict:
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="payload too large")
    _verify_signature(body, request.headers.get("X-Hub-Signature-256"))

    if request.headers.get("X-GitHub-Event") != "pull_request":
        return {"status": "ignored", "reason": "not a pull_request event"}

    payload = await request.json()
    if payload.get("action") not in ANALYZABLE_ACTIONS:
        return {"status": "ignored", "reason": f"action {payload.get('action')}"}

    repo = validate_repo((payload.get("repository") or {}).get("full_name", ""))
    number = validate_number((payload.get("pull_request") or {}).get("number"))
    background.add_task(_analyze_and_post, repo, number)
    # "accepted", not "queued": BackgroundTasks is in-process best-effort —
    # a restart drops in-flight work. A real queue is the Level-3 change
    # (docs/IMPLEMENTATION_PLAN.md).
    return {"status": "accepted", "repo": repo, "pr": number}
