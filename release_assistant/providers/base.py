"""Provider layer entry point.

The contracts (PRData, FileDiff, RepoProvider) and the platform-neutral diff
utilities live in core/types.py so that the dependency direction is strictly
providers → core. This module re-exports them for convenience.

Platform-specific helpers (e.g. GitHub's closing-keyword ticket extraction)
live in their own provider modules.
"""

from ..core.types import (  # noqa: F401  (re-exports)
    MAX_DIFF_CHARS,
    TRUNCATION_MARKER,
    FileDiff,
    PRData,
    RepoProvider,
    clip_diff,
    parse_unified_diff,
)
