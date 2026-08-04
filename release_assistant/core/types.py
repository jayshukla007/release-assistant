"""Platform-neutral contracts the pipeline depends on.

These live in core (not in providers/) so the dependency direction is strictly
providers → core: a new adapter (GitLab, Bitbucket, …) imports the contract
from here and never the other way around.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from .schemas import TicketRef

MAX_DIFF_CHARS = 200_000  # context guard for very large PRs
TRUNCATION_MARKER = "\n... [diff truncated by release-assistant: size limit reached — findings may be incomplete] ...\n"


@dataclass
class FileDiff:
    path: str
    status: str  # added | modified | deleted | renamed
    additions: int
    deletions: int
    patch: str  # this file's portion of the unified diff


@dataclass
class PRData:
    source: str  # github | fixture
    repo: str
    number: int
    title: str
    description: str
    url: str | None = None
    author: str | None = None  # intentionally unused in prompts (data minimization)
    files: list[FileDiff] = field(default_factory=list)
    ticket: TicketRef | None = None
    diff_truncated: bool = False
    # True when the description DID reference a ticket but resolution failed
    # (rate limit, deleted issue) — distinct from "no reference at all".
    ticket_refs_unresolved: bool = False


class RepoProvider(Protocol):
    async def get_pr(self, repo: str, number: int) -> PRData: ...

    async def post_comment(self, repo: str, number: int, body: str) -> str:
        """Post the report as a PR comment. Returns a URL/path of the comment."""
        ...


def clip_diff(diff_text: str) -> tuple[str, bool]:
    """Enforce the size guard. Returns (possibly truncated text, was_truncated).

    Truncation is reported by this return value ONLY — never inferred from
    marker text, which a PR author could spoof.
    """
    if len(diff_text) > MAX_DIFF_CHARS:
        return diff_text[:MAX_DIFF_CHARS] + TRUNCATION_MARKER, True
    return diff_text, False


# git quotes paths containing non-ASCII/control characters:  diff --git "a/café.py" "b/café.py"
_DIFF_HEADER = re.compile(r'^diff --git (?:"a/(.+?)"|a/(.+?)) (?:"b/(.+?)"|b/(.+?))$', re.MULTILINE)


def parse_unified_diff(diff_text: str) -> list[FileDiff]:
    """Split a unified diff into per-file chunks with basic stats."""
    headers = list(_DIFF_HEADER.finditer(diff_text))
    files: list[FileDiff] = []
    for i, match in enumerate(headers):
        start = match.start()
        end = headers[i + 1].start() if i + 1 < len(headers) else len(diff_text)
        chunk = diff_text[start:end]
        old_path = match.group(1) or match.group(2)
        new_path = match.group(3) or match.group(4)

        if "\nnew file mode" in chunk:
            status, path = "added", new_path
        elif "\ndeleted file mode" in chunk:
            status, path = "deleted", old_path
        elif "\nrename from " in chunk:
            status, path = "renamed", new_path
        else:
            status, path = "modified", new_path

        # Count only inside hunks so content lines that happen to start with
        # "---"/"+++" (e.g. deleted SQL comments) are not mistaken for headers.
        additions = deletions = 0
        in_hunk = False
        for line in chunk.splitlines():
            if line.startswith("@@"):
                in_hunk = True
            elif in_hunk and line.startswith("+"):
                additions += 1
            elif in_hunk and line.startswith("-"):
                deletions += 1
        files.append(FileDiff(path=path, status=status, additions=additions, deletions=deletions, patch=chunk))
    return files
