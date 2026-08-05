"""GitHub provider.

Read-only analysis of any public PR works WITHOUT a token (GitHub allows 60
unauthenticated API requests/hour). A token is required only to post comments
or raise rate limits. The token needs pull-request read/write scope only —
the agent never needs (and must never be given) code write or merge rights.
"""

from __future__ import annotations

import os
import re

import httpx

from ..core.publisher import demote_to_body
from ..core.schemas import TicketRef
from ..core.types import PRData, ReviewPlan, ReviewResult, clip_diff, parse_unified_diff

API = "https://api.github.com"

# Closing keywords GitHub recognizes for linking issues, e.g. "Closes #12".
# Deliberately NO bare-"#N" fallback: guessing the ticket from a passing
# mention feeds the alignment agent a wrong intent to diff against, which
# is worse than the honest "no linked ticket" flag.
_TICKET_REF = re.compile(r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#(\d+)")


def extract_ticket_refs(text: str) -> list[int]:
    """Issue numbers linked by closing keywords in a PR description."""
    seen: set[int] = set()
    return [int(n) for n in _TICKET_REF.findall(text or "") if not (int(n) in seen or seen.add(int(n)))]


MAX_TICKET_LOOKUPS = 3  # cap: one API call per ref, and refs are author-controlled
_REPO_RE = re.compile(r"^[A-Za-z0-9][\w.-]{0,99}/[A-Za-z0-9][\w.-]{0,99}$")


class GitHubError(RuntimeError):
    pass


def _safe_repo(repo: str) -> str:
    """Defense in depth: these values are interpolated into API paths and httpx
    resolves '../', so an unvalidated repo string chooses the request target."""
    if not isinstance(repo, str) or not _REPO_RE.match(repo):
        raise GitHubError(f"invalid repository identifier: {repo!r} (expected owner/name)")
    return repo


def _safe_number(number: object) -> int:
    try:
        value = int(number)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise GitHubError(f"invalid PR number: {number!r}") from None
    if value <= 0:
        raise GitHubError(f"invalid PR number: {number!r}")
    return value


class GitHubProvider:
    def __init__(self, token: str | None = None):
        self._token = token

    @property
    def token(self) -> str | None:
        """Resolved lazily at request time, not at construction: entry points
        build the provider before load_config() has loaded .env, so an
        __init__-time snapshot would silently miss the token (write calls
        would fail with missing_token despite a configured .env)."""
        return self._token or os.environ.get("GITHUB_TOKEN") or None

    def _headers(self, accept: str = "application/vnd.github+json") -> dict:
        headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "release-assistant-poc"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def get_pr(self, repo: str, number: int) -> PRData:
        repo, number = _safe_repo(repo), _safe_number(number)
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            meta_resp = await client.get(f"{API}/repos/{repo}/pulls/{number}", headers=self._headers())
            if meta_resp.status_code == 404:
                raise GitHubError(f"PR not found: {repo}#{number} (private repos need GITHUB_TOKEN)")
            if meta_resp.status_code == 403:
                raise GitHubError("GitHub rate limit hit — set GITHUB_TOKEN in .env to raise it (5000 req/h)")
            meta_resp.raise_for_status()
            meta = meta_resp.json()

            diff_resp = await client.get(
                f"{API}/repos/{repo}/pulls/{number}",
                headers=self._headers(accept="application/vnd.github.diff"),
            )
            if diff_resp.status_code == 406:
                # GitHub refuses to render very large diffs — degrade to a
                # flagged partial analysis instead of crashing.
                diff_text, truncated = "", True
            else:
                diff_resp.raise_for_status()
                diff_text, truncated = clip_diff(diff_resp.text)

            ticket = None
            refs = extract_ticket_refs(meta.get("body") or "")[:MAX_TICKET_LOOKUPS]
            for ref in refs:
                issue_resp = await client.get(f"{API}/repos/{repo}/issues/{ref}", headers=self._headers())
                # Skip refs that are actually PRs or don't exist.
                if issue_resp.status_code == 200 and "pull_request" not in issue_resp.json():
                    issue = issue_resp.json()
                    ticket = TicketRef(
                        id=f"#{issue['number']}",
                        title=issue.get("title", ""),
                        body=issue.get("body") or "",
                        url=issue.get("html_url"),
                    )
                    break

        return PRData(
            source="github",
            repo=repo,
            number=number,
            title=meta.get("title", ""),
            description=meta.get("body") or "",
            url=meta.get("html_url"),
            files=parse_unified_diff(diff_text),
            ticket=ticket,
            diff_truncated=truncated,
            ticket_refs_unresolved=bool(refs) and ticket is None,
        )

    async def post_comment(self, repo: str, number: int, body: str) -> str:
        repo, number = _safe_repo(repo), _safe_number(number)
        if not self.token:
            raise GitHubError("Posting comments requires GITHUB_TOKEN (fine-grained: pull-requests write)")
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{API}/repos/{repo}/issues/{number}/comments",
                headers=self._headers(),
                json={"body": body},
            )
            resp.raise_for_status()
            return resp.json().get("html_url", "")

    async def post_review(self, repo: str, number: int, plan: ReviewPlan) -> ReviewResult:
        """Post a review with line-anchored comments via the Pulls Reviews API.

        The publisher verifies every anchor against the diff, so a 422 should
        not happen — but GitHub can still reject the payload (the branch moved
        between analysis and posting; REQUEST_CHANGES on the token owner's own
        PR). Rather than lose the review, retry once with the inline comments
        demoted into the body and the event downgraded to COMMENT — and report
        that honestly in the ReviewResult.
        """
        repo, number = _safe_repo(repo), _safe_number(number)
        if not self.token:
            raise GitHubError("Posting reviews requires GITHUB_TOKEN (fine-grained: pull-requests write)")
        payload = {
            "body": plan.body,
            "event": plan.event,
            "comments": [
                {"path": c.path, "line": c.line, "side": "RIGHT", "body": c.body} for c in plan.comments
            ],
        }
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(f"{API}/repos/{repo}/pulls/{number}/reviews", headers=self._headers(), json=payload)
            demoted = False
            if resp.status_code == 422:
                demoted = True
                resp = await client.post(
                    f"{API}/repos/{repo}/pulls/{number}/reviews",
                    headers=self._headers(),
                    json={"body": demote_to_body(plan), "event": "COMMENT", "comments": []},
                )
            resp.raise_for_status()
            return ReviewResult(
                url=resp.json().get("html_url", ""),
                inline_comments=0 if demoted else len(plan.comments),
                event="COMMENT" if demoted else plan.event,
                demoted=demoted,
            )

    async def list_posted_bodies(self, repo: str, number: int) -> list[str]:
        """Bodies of reviews and inline review comments already on this PR;
        core extracts its own fingerprint markers from them. RAISES on any
        non-200 so the caller can record that dedup ran degraded instead of
        silently treating a rate-limited listing as 'nothing posted yet'.
        Pagination capped at 300 items per endpoint (a marker past that cap
        degrades to one duplicate comment, which is recoverable)."""
        repo, number = _safe_repo(repo), _safe_number(number)
        bodies: list[str] = []
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            for endpoint in (f"pulls/{number}/comments", f"pulls/{number}/reviews"):
                for page in range(1, 4):
                    resp = await client.get(
                        f"{API}/repos/{repo}/{endpoint}",
                        headers=self._headers(),
                        params={"per_page": 100, "page": page},
                    )
                    if resp.status_code != 200:
                        raise GitHubError(f"listing existing reviews failed with HTTP {resp.status_code}")
                    items = resp.json()
                    bodies.extend(item.get("body") or "" for item in items)
                    if len(items) < 100:
                        break
        return bodies
