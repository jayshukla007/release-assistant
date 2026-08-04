# Implementation & Productionalization Plan

Three levels; nothing built at one level is thrown away at the next. The core engine never
changes — each level adds a trigger and a tenancy model in front of it.

## Level 0 — this PoC (done)

CLI + fixtures + eval harness + dashboard + Action workflow + webhook server + Docker image.
Runs for $0 on free-tier Gemini. Quality is measured (golden set), safety posture documented.

## Level 1 — team adoption via GitHub Action (weeks 1–4)

**What:** pilot teams add `.github/workflows/release-assistant.yml` + the
**centrally-issued paid-tier key** (no-training endpoint) as a secret. Free-tier keys are
demo-only (GOVERNANCE.md) — internal code never rides a free tier. InfoSec review of the
data flow is the week-1 gate. Every PR gets a risk report comment; report JSON uploads as
a build artifact; the dashboard publishes per repo.

**Why first:** zero hosting, zero new infrastructure approvals, per-team opt-in — and it
is already built.

**Exit criteria to Level 2 cutover:** ≥2 pilot teams, 4 weeks of usage (weeks 1–4,
overlapping the Level-2 build), and the adoption metrics below trending positive.

## Level 2 — hosted pilot for one org (build weeks 3–8, traffic cutover ~week 5)

**What:** the existing container (`release-assistant serve`) deployed to Cloud Run (or
Fargate), org-level webhook, bot-account token, secrets in Secret Manager, reports to a
bucket, dashboard served as a static site from that bucket. Paid-tier model key
(`max_concurrency` raised — analysis drops to ~30s), Langfuse (self-hosted or cloud) for
tracing and eval-score dashboards.

**New work (small):** org webhook config, IaC for one service + one bucket, retention
policy for reports (e.g. 90 days), on-call runbook (the service is stateless; restart is
recovery).

**Quality operations (the trust part):**
- Golden set grows with every false positive/negative reported by pilot users — a
  triage-to-eval-case loop, so the eval gate hardens with use.
- CI gate: prompts/models change only through PRs that pass `release-assistant eval`.
- Weekly metrics review: precision proxy (👍/👎 reactions on comments), time-to-first-review
  on covered repos vs. baseline, comment-mute rate (the honest adoption signal).
- Cost guardrails: per-repo daily analysis caps, alert at token-budget thresholds.

**Chunking for large PRs:** per-file map-reduce analysis replaces the truncation fallback.

## Level 3 — multi-tenant product (quarter 2, decision point)

**What:** a GitHub App (install-flow, per-installation scoped tokens), Pub/Sub queue between
webhook and stateless workers (webhooks ack in ms; analyses take ~30s; bursts buffer),
per-tenant quotas/rate limits/report isolation, billing decision (BYOK vs. bundled tokens).

**Why a decision point:** Level 3 is a product commitment, not an engineering step. The
Level-2 pilot's metrics (below) are the go/no-go evidence.

## Success metrics

| Metric | Source | Target (pilot) |
|---|---|---|
| Recall on growing golden set | eval harness (CI gate) | guardrail: ≥ 0.80, never regresses |
| Precision on growing golden set | eval harness (CI gate) | guardrail: ≥ 0.70, never regresses |
| Useful-finding rate | weekly 2-question dev survey + comment reactions | ≥ 60% positive (success metric) |
| Time-to-first-HUMAN-review | GitHub API vs. same repos' trailing 12-week baseline | −20% (success metric) |
| Escaped-defect rate on covered repos | incident/bug tracker tags, week-8 report | directional ↓ |
| Cost per PR | first-party accounting | < $0.05 (Flash, paid tier) |
| Comment-mute/disable rate | repo config audit + survey | kill: ≥3 of ~18 pilot devs mute |

Golden-set numbers are **guardrails** (they gate regressions in CI); the pilot's verdict
comes from the field metrics. Ownership: the platform team owns the service (~0.2 FTE
steady-state at Level 2); on a week-8 "stop", Level-1 workflows are removed in week 9.

## Team & effort estimate

| Phase | Effort |
|---|---|
| Level 1 rollout + pilot support | 1 engineer, part-time, 2 weeks |
| Level 2 hosted pilot | 1–2 engineers, 4–6 weeks (mostly IaC + quality ops loop) |
| Level 3 | 2–3 engineers, ~a quarter — only on pilot success |

## Risks & mitigations

| Risk | Mitigation |
|---|---|
| Review-bot fatigue (noise) | Verifier pass + clean-PR eval control + mute-rate metric with a kill threshold |
| Free/paid tier rate limits during bursts | Sequential mode + backoff now; queue at Level 3 |
| Vendor/model regression | Eval gate on every change; vendor-portable client (ADR-2) |
| Data governance objections | Advisory-only permission ceiling, sanitizer choke point, paid-tier/no-training endpoints, self-hosted tracing (GOVERNANCE.md) |
| "Why not buy CodeRabbit/Copilot?" | Differentiation is cross-artifact release reasoning (ADR-9) + org-context grounding + owned quality gate; buy remains an option the pilot data can inform |
