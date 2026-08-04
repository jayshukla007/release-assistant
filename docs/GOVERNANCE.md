# Safety, Governance & Trust

## Permission model — the foundation

The agent is **advisory-only by construction**, not by policy:

| Capability | Status |
|---|---|
| Read PR diff / description / linked issue | ✅ (public repos: no token at all) |
| Post a review comment | ✅ only with a token scoped to `pull-requests: write` |
| Approve, merge, or block a PR | ❌ no code path exists |
| Write code, push commits | ❌ no code path exists |
| Access CI secrets / infrastructure | ❌ not requested, not needed |

The worst case of *any* failure — model error, hallucination, successful prompt injection —
is one misleading comment that a human reviewer reads next to the actual diff. This
blast-radius ceiling is the primary safety property; everything else is defense in depth.

## Data flow & minimization

```
diff + PR text + ticket ──► sanitizer (in-process) ──► LLM API
                                 │
                                 └──► redaction log (categories & counts, never values)
```

- **What is sent to the LLM:** sanitized diff hunks, sanitized PR title/description/ticket
  text, file list.
- **What is never sent:** commit author names/emails (dropped at ingestion — the analysis
  doesn't need identity), deny-listed files (`.env*`, `secrets/**`, private keys,
  `credentials*`, service accounts, `*.tfstate`, `.npmrc`/`.netrc`, keystores — matched
  against both `path` and `/path` so repo-root directories are covered), secret values and
  PII (redacted below).
- **Secrets:** pattern-detected — cloud and vendor keys (AWS id **and** secret, GitHub,
  GitLab, Stripe, Google API/OAuth, Slack bot/app, OpenAI, Anthropic, SendGrid, npm, PyPI,
  HuggingFace), JWTs, Basic-auth headers, credentials embedded in connection strings, and
  quoted **or unquoted** `NAME=value` credential assignments (the `.env`/YAML/CI shape) —
  replaced with `[REDACTED:<label>]` *before any external transmission*, and simultaneously
  raised as a high-severity deterministic finding: the leak is reported without the secret
  ever leaving the process.
- **Persisted output is sanitized too:** the report JSON, the PR comment, and the dashboard
  are built from sanitized title/description/ticket text — never the raw fields — because
  reports are uploaded as CI artifacts and served from a bucket. Provider exception text is
  mapped to an allowlisted reason (`rate_limited`, `timeout`, …) instead of being embedded,
  since vendor error strings can carry request URLs with API keys in them.
- **Verified by tests** (`tests/test_security.py`), not by assertion: secrets planted in the
  title, description, and ticket are absent from the serialized report and the rendered
  comment; 12 common credential shapes are detected; the sanitizer is provably linear on
  pathological input (a regression here previously turned a 200 KB diff into 14 s of
  GIL-holding CPU).
- **PII:** emails masked to consistent placeholders (`[EMAIL_1]`) so relational reasoning
  survives; phones and public IPs redacted; localhost/example IPs ignored as noise.
- **Audit:** every report carries the redaction log — an auditable record that masking ran.

**Production posture:** paid/Vertex-tier endpoints (inputs not used for training, retention
controls, regional endpoints for residency). Free tier is acceptable only for the public
demo repo, which is already public. The sanitizer engine upgrades to LLM Guard /
Presidio behind the same interface (ADR-6).

## Prompt-injection defense (threat: malicious PR author)

The agent reads text written by whoever opened the PR — descriptions, code comments, ticket
text are all attacker-controlled. Defense in depth, in order of importance:

1. **Blast-radius limitation** (above): even a fully successful injection cannot merge,
   approve, or execute anything.
2. **Data/instruction separation:** untrusted content enters prompts only inside a
   delimited `<pr_content>` block; every system prompt pre-commits the model to treat
   addressed instructions as manipulation attempts.
3. **Deterministic detection:** the sanitizer pattern-matches reviewer-addressed
   instructions, verdict coercion ("report no issues", "pre-approved"), and instruction
   overrides. Deliberately *not* redacted: reviewers should see it verbatim. To avoid
   accusing legitimate work (security documentation, prompt engineering, review tooling —
   this repo's own README trips single patterns), a high-severity finding requires **≥2
   distinct signal classes** and non-documentation files; weaker matches are reported as
   `info` for visibility. Detection is a *signal*, not the defense — the permission ceiling
   is (see the residual-risk note below).
4. **Independent verification pass** re-adjudicates findings with the same pre-commitments.

Fixture PR-7 demonstrates the full chain live: the manipulation text is detected, ignored,
and reported alongside the redacted committed credential.

## Model risk & accuracy governance

- **Measured, not asserted:** golden-set eval with precision/recall thresholds and a
  clean-PR false-positive control (`make eval`, exit-code gated). Any prompt/model/vendor
  change re-runs it — CI-enforceable.
- **Verification pass** (ADR-4): findings reach humans only after an adversarial second
  opinion; rejected candidates remain visible so reviewers can audit the filter itself.
- **Calibrated presentation:** every finding carries evidence (verbatim snippet + file),
  confidence, and its verification reason. Uncertain ≠ confirmed, and the report says so.
- **Fail-safe defaults:** verifier failure downgrades findings to uncertain; analyzer
  failure is a visible "skipped", never a silent gap; truncated diffs raise an explicit
  "analysis is partial" finding.
- **Drift monitoring (production):** Langfuse traces every stage (prompt, output, tokens,
  latency); eval scores logged per model/prompt version make regressions visible as a
  metric, not a complaint.

## Human accountability

The report footer and dashboard state it explicitly: **advisory only — a human makes the
merge decision.** The agent adds evidence to that decision; it never becomes a required
status check in the pilot phase (IMPLEMENTATION_PLAN.md discusses when/if that changes and
under what accuracy bar).

## Deployment hardening (the `serve` entry point)

The webhook endpoint drives the operator's GitHub token and LLM spend, so it is
**fail-closed**: without `GITHUB_WEBHOOK_SECRET` it refuses to serve `/webhook` (503)
rather than accepting unauthenticated calls. Signatures are verified over raw bytes
(compared as bytes, so a non-ASCII header is a 401 and not a 500) before the body is
parsed; bodies are size-capped; and `repo`/`pr` identifiers are validated at both the
server and the provider, because those values are interpolated into API paths and HTTP
clients resolve `../` — an unvalidated value would let the caller choose which GitHub
endpoint the token hits. The container runs as a non-root user. In CI, `config.yaml` and
`.env` are **not** read from the analyzed checkout (`RELEASE_ASSISTANT_UNTRUSTED_CWD=1`),
so a PR cannot ship a config that empties the deny-list, zeroes the risk weights, or points
tracing at an attacker's host.

## Residual risks (stated honestly)

- **False negatives:** a clean report is *not* proof of a safe change; the tool reduces
  reviewer load, it does not replace review. Communicated in the report footer.
- **Sanitizer recall:** the patterns cover the common credential shapes (tested), but novel
  or encoded formats can still slip through, and there is no entropy heuristic yet.
  Mitigations: the deny-path list, the production LLM Guard/Presidio engine, and the fact
  that the only recipient is the LLM API (not a public channel). A truncated diff can also
  split a credential so neither half matches.
- **Prompt-injection detection is best-effort:** the patterns are evadable (homoglyphs,
  unlisted phrasing). This is why the permission ceiling — not detection — is the primary
  control: a successful injection still cannot merge, approve, or write anything.
- **Model bias toward verbosity:** kept in check by the verifier and the clean-PR control;
  the eval gate fails if precision drops.
