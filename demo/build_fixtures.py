#!/usr/bin/env python3
"""Generate diff.patch for every fixture from its after/ file tree.

For each demo/fixtures/pr-N/after/<repo-relative-path>, diff it against
demo/repo/<repo-relative-path> with `git diff --no-index` (so hunks are always
valid unified diffs) and rewrite the headers to repo-relative a/ b/ paths.

Re-run after editing demo/repo or any fixture's after/ files:
    python demo/build_fixtures.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

DEMO = Path(__file__).parent
REPO = DEMO / "repo"
FIXTURES = DEMO / "fixtures"


def diff_one(base: Path, after: Path, rel: str) -> str:
    base_arg = str(base) if base.is_file() else "/dev/null"
    proc = subprocess.run(
        ["git", "diff", "--no-index", "--unified=3", base_arg, str(after)],
        capture_output=True,
        text=True,
        check=False,  # git diff --no-index exits 1 when files differ
    )
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"git diff failed for {rel}: {proc.stderr}")

    lines = []
    for line in proc.stdout.splitlines():
        if line.startswith("diff --git "):
            lines.append(f"diff --git a/{rel} b/{rel}")
        elif line.startswith("--- "):
            lines.append("--- /dev/null" if base_arg == "/dev/null" else f"--- a/{rel}")
        elif line.startswith("+++ "):
            lines.append(f"+++ b/{rel}")
        else:
            lines.append(line)
    return "\n".join(lines) + "\n" if lines else ""


def build_fixture(pr_dir: Path) -> int:
    after_root = pr_dir / "after"
    if not after_root.is_dir():
        print(f"  {pr_dir.name}: no after/ directory, skipped")
        return 0
    chunks = []
    for after_file in sorted(after_root.rglob("*")):
        if not after_file.is_file():
            continue
        rel = after_file.relative_to(after_root).as_posix()
        chunk = diff_one(REPO / rel, after_file, rel)
        if chunk:
            chunks.append(chunk)
    patch = "".join(chunks)
    (pr_dir / "diff.patch").write_text(patch)
    print(f"  {pr_dir.name}: {len(chunks)} file diff(s), {len(patch)} chars")
    return len(chunks)


def main() -> int:
    total = 0
    for pr_dir in sorted(FIXTURES.glob("pr-*")):
        total += build_fixture(pr_dir)
    print(f"Done: {total} file diffs across fixtures.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
