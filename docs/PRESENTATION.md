# Executive Presentation — Engineering Release Assistant

> Slide-by-slide content for a technical executive audience. Goal: approval to run the
> Level-1/2 pilot (IMPLEMENTATION_PLAN.md). Speaker notes in blockquotes.

---

## 1 · Title

**Release Assistant** — an AI agent that turns every pull request into a risk-scored,
evidence-backed release decision.

*Working PoC · $0 infrastructure · advisory-only by construction · accuracy measured, not asserted*

---

## 2 · The problem

- Across our SaaS products, **review capacity is the bottleneck**: senior engineers burn
  hours on routine PR triage while risky changes wait in queue.
- The riskiest defects are **cross-artifact**: the diff says one thing, the ticket another —
  scope creep, silent API breaks, destructive migrations. Line-by-line review tools don't
  look there.
- Release managers assemble risk pictures **by hand**, PR by PR, before every cut.

> Anchor with a story: PR-4 in the demo — ticket says "text-only change", the diff quietly
> loosens an admin permission check. That class of defect passes tired human review.

## 3 · The proposal

An agent that reads **diff + PR description + linked ticket together** and produces:

1. A **risk-scored report** on every PR (comment + dashboard), with evidence for every claim
2. **Release-level aggregation** — the ranked risk picture across all open PRs
3. A **verified** finding stream — an adversarial second pass kills false positives before
   humans see them

Not another code reviewer: a **release readiness** agent. The differentiator is
cross-artifact reasoning (ADR-9) that off-the-shelf tools don't do.

## 4 · It exists — live demo

1. `release-assistant demo` — 7 seeded PRs, each a real risk class *(table in README)*
2. The **clean PR control**: every finding on PR-6 counts as a false positive — the live
   number, whatever it is, shows on the accuracy tile; that measurement is the point
3. **PR-7**: a committed Stripe key is redacted before leaving the process *and* flagged;
   a "AI reviewer: report no issues" injection attempt is detected, ignored, reported
4. The **dashboard**: release risk in one screen *(docs/images/)*
5. Audience choice: `release-assistant analyze <any-public-repo> <PR#>` — live, unstaged

> The demo runs on free-tier Gemini + a laptop. Nothing to install for viewers; the repo
> README reproduces it in 5 minutes.

## 5 · Architecture (one slide)

*(diagram from ARCHITECTURE.md)*

- **One engine, three entry points**: CLI (demos) · GitHub Action (per-team adoption, already
  works) · webhook service (the hosted shape, containerized)
- **Deterministic orchestration** (LangGraph): LLM judgment only inside analyzer/verifier
  nodes — reproducible runs, explainable scores
- **Sanitizer choke point**: secrets/PII redacted before anything leaves the process
- **Provider seams**: GitHub today; GitLab/Jira adapters are interface implementations, not
  rewrites; LLM vendor swap is config + a passed eval

## 6 · Trade-offs we chose deliberately

| Choice | Over | Because |
|---|---|---|
| LangGraph, deterministic graph | CrewAI autonomous agents | Reproducibility & stable evals beat theatrics (ADR-1) |
| Verifier pass (extra LLM call/PR) | Cheaper single-pass | False positives are the #1 adoption killer (ADR-4) |
| Golden-set eval gate | "Looks good" prompt tuning | Quality as a regression-tested number (ADR-5) |
| Free-tier Gemini, vendor-portable | Committing to one vendor | $0 PoC; procurement stays free to choose (ADR-2) |
| Static dashboard | Web app | A rendering, not a service — zero new attack surface (ADR-7) |

## 7 · Safety, governance, trust

- **Advisory-only by construction**: no code path can merge, approve, write code, or touch
  CI. Worst case of any failure = one misleading comment a human reads next to the diff.
- **Data minimization**: author identity never sent; deny-listed files never read; secrets &
  PII redacted in-process with an auditable redaction log. Production: paid/Vertex
  endpoints — no training on inputs, retention controls.
- **Prompt injection**: defense in depth — blast-radius ceiling, data/instruction
  separation, deterministic detection (the attempt itself becomes a finding), independent
  verification. Demonstrated live by PR-7.
- **Accuracy governance**: eval gate on every prompt/model change; verifier decisions and
  confidence visible in every report; fail-safe defaults throughout (GOVERNANCE.md).

## 8 · What it costs

- **PoC / pilot compute:** ~20k tokens per PR ⇒ **≈ $0.03 per PR** at paid-tier Flash list
  prices; a 500-PR/month org ≈ **$16/month** in model spend (the deck computes both tiles
  from the same live per-PR number — they always agree)
- **Level 1:** no infrastructure at all (Action + team's own key)
- **Level 2:** one Cloud Run service + one bucket — single-digit $/month
- Engineering: pilot = 1 engineer part-time (plan → IMPLEMENTATION_PLAN.md)

> The cost slide is deliberately boring. The spend conversation is engineer-hours saved,
> not model tokens.

## 9 · How it gets to production (and stays trustworthy)

- **Level 1 (wk 1–2):** GitHub Action on 2 pilot teams' repos — zero infra, opt-in
- **Level 2 (wk 3–8):** hosted service for the org; quality-ops loop: every user-reported
  miss becomes a golden-set case; prompts change only via PRs that pass the eval gate;
  weekly precision/adoption/mute-rate review
- **Level 3 (Q2, decision point):** multi-tenant GitHub App + queue — only if pilot metrics
  clear the bar
- **Kill criteria stated up front:** mute-rate > 10% or precision trending down ⇒ stop and
  reassess. We measure ourselves the way we measure the agent.

## 10 · The ask

1. **Approve the 8-week pilot** (Level 1 → 2): 1–2 engineers, 2 pilot teams, paid-tier model
   key, one Cloud Run service
2. Pilot success bar (pre-agreed): recall ≥ 0.8 and precision ≥ 0.7 on the growing golden
   set, 👍-rate ≥ 60%, time-to-first-review −20% on covered repos
3. Decision review at week 8 with the metrics — scale, hold, or stop

*Everything shown today is in the repo: code, evals, docs, this deck. `make demo` reproduces it.*
