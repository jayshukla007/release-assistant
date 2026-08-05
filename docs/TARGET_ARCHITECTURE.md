# Target Architecture — Production Release Assistant

What this system becomes with real budget. Companion to
[IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) (which sequences the rollout);
this document describes the destination: a multi-tenant, org-context-aware
release assistant whose accuracy is an operated, measured property.

The PoC's load-bearing decisions are **budget-independent** and survive
unchanged: deterministic orchestration (LLM judgment only inside agent/verifier
nodes), the Verification Gate before anything reaches a human, one sanitizer
choke point before any byte leaves the boundary, Report JSON as the single
source of truth, and the golden-set eval as the regression gate on every
prompt/model change. Money upgrades the layers around them.

## System overview

```mermaid
flowchart TB
    subgraph sources["Sources (per tenant)"]
        GH["GitHub App<br/>per-installation tokens"]
        GL["GitLab / Bitbucket<br/>same provider protocol"]
        TK["Jira / Linear<br/>ticket providers"]
    end
    subgraph ingest["Ingestion"]
        WH["Webhook front door<br/>signature check, ack in ms"]
        Q["Queue (Pub/Sub / SQS)<br/>per-PR idempotency key,<br/>per-tenant fair scheduling"]
    end
    subgraph workers["Stateless analysis workers (autoscale on queue lag)"]
        SAN["Sanitizer choke point<br/>deny-paths → secret scan →<br/>ML PII (Presidio) → pseudonymize"]
        CTX["Context builder<br/>code graph, org memory RAG,<br/>CI signals, ownership"]
        AG["Specialist agents<br/>frontier model, prompt-cached context"]
        SBX["Ephemeral sandbox<br/>run changed tests, dry-run migrations"]
        VF["Verification Gate<br/>strongest model, 3-vote ensemble"]
        PUB["Publisher<br/>line-anchored reviews, idempotent"]
    end
    subgraph state["State & serving"]
        PG["Postgres (RLS per tenant)<br/>reports, verdicts, audit"]
        OS["Object storage<br/>artifacts, per-tenant KMS"]
        APP["Dashboard web app<br/>org/team/repo drill-down"]
        SLK["Slack / IDE surfaces<br/>(renderers of Report JSON)"]
    end
    subgraph quality["Quality plane"]
        LF["Langfuse (self-hosted, VPC)<br/>traces, costs, eval scores,<br/>annotation queues"]
        EV["Eval service<br/>golden set (100s), nightly + CI gate,<br/>shadow-mode A/B"]
        FB["Feedback intake<br/>reactions, dismissals → labeling"]
    end
    GH & GL --> WH --> Q --> SAN --> CTX --> AG --> VF --> PUB
    TK --> CTX
    AG <--> SBX
    PUB --> PG --> APP & SLK
    PG --> OS
    workers -. sanitized traces only .-> LF
    FB --> EV --> LF
    APP --> FB

    classDef ai fill:#e8f0fb,stroke:#2a78d6,stroke-width:2px
    class AG,VF ai
```

## 1. Model layer — tiered, routed, ensembled

| Job | Model tier | Why |
|---|---|---|
| Specialist agents | Frontier (Sonnet-class) | Largest single accuracy lever; shrinks the run-to-run precision variance the PoC measured (0.80–0.92) |
| Verification Gate | Strongest available (Opus-class), **3-vote ensemble, majority rule** | The precision firewall; ~22% of tokens today — tripling it is cheap relative to reviewer trust |
| Routing aids, summaries | Small/fast (Haiku-class) | Latency and cost hygiene |

All behind the existing `LLMClient` protocol — model changes are config plus a
passing eval run, never code. **Prompt caching** on the shared PR-context block
(today every agent pays for the same diff; cached, it is paid once). Vendor
portability stays (ADR-2): the eval gate is what makes switching safe.

## 2. Context layer — what a senior reviewer sees (the moat)

Diff-only review caps out. Production agents receive, per PR:

- **Code graph:** tree-sitter/LSP index of the repo; agents get callers/callees
  and type contracts of every changed symbol, not just hunks. Most escaped
  defects are cross-file.
- **Org memory (RAG):** past incidents/postmortems, prior review comments on
  the same files, coding standards, runbooks. "This file caused SEV-2 #341"
  is a finding no diff-only tool produces.
- **Live signals:** CI status and coverage deltas, CODEOWNERS/service-catalog
  ownership, deploy windows.
- **Ephemeral sandbox (highest tier):** actually run the changed tests; dry-run
  migrations against a schema copy. The migration agent's inferences become
  verified facts.

Retrieved context passes through the same sanitizer as the diff — org memory
is inside the trust boundary, but what leaves for the model API is not.

## 3. Serving layer — multi-tenant scaling

**Tenancy model:** one GitHub App installation (or GitLab group) = one tenant.

- **Front door:** webhook service verifies signatures and acks in milliseconds;
  everything else is async. Analyses (~30s paid-tier) buffer through a queue.
- **Queue discipline:** per-PR idempotency key (removes the concurrent-publish
  race by construction — supersedes the PoC's in-process lock); per-tenant
  **weighted fair scheduling** and concurrency budgets so one org's monorepo
  storm cannot starve others; DLQ + replay for poison messages.
- **Workers:** stateless containers autoscaling on queue lag. Sizing is
  arithmetic: one analysis ≈ 8–12 LLM calls / ~30s; 10k PRs/day ≈ 4 analyses/min
  sustained ≈ a handful of workers plus burst headroom — the real ceiling is
  **provider rate limits**, managed as a pooled token budget with per-tenant
  sub-budgets and admission control (defer, never silently degrade).
- **State:** Postgres with row-level security per tenant (reports, verdicts,
  audit log); object storage with per-tenant prefixes and KMS keys; report
  retention policy per tenant (e.g. 90 days).
- **Isolation ladder:** RLS for standard tenants → dedicated cell (own queue,
  workers, DB) for regulated/data-residency tenants. Same images, different
  blast radius.
- **Caching:** prompt-cache the context block; skip re-analysis when a
  `synchronize` event's diff hash is unchanged; memoize the code-graph index
  per commit SHA.
- **Surfaces:** dashboard becomes an authenticated web app (SSO, org/team/repo
  drill-down, trend lines); Slack digests and IDE annotations are additional
  renderers of the same Report JSON — no new data paths.

## 4. Observability & evals — Langfuse vs LangSmith

**Recommendation: self-hosted Langfuse in the VPC** as the system of record.

| Criterion | Langfuse (self-hosted) | LangSmith |
|---|---|---|
| Data sovereignty | Traces never leave the VPC — no second DPA for trace content | SaaS by default; self-hosted requires Enterprise |
| License/cost shape | OSS core, pay infra | Per-seat/usage SaaS pricing |
| LangGraph integration | Callback handler (already wired in `core/llm.py`, fail-open) | Native, near-zero-config |
| Evals & datasets | Datasets, scores, annotation queues | Datasets, experiments, annotation queues (slightly richer UX) |
| Scale | v3 is ClickHouse-backed; horizontal | Managed for you |

Traces contain **sanitized-but-proprietary code** — that makes trace storage a
governance decision, not a tooling preference, and it is why GOVERNANCE.md
already names self-hosted Langfuse. LangSmith Enterprise (hybrid/self-hosted)
is the alternative if a managed control plane is worth the contract; the
integration surface is small either way, so this choice is reversible.

How it is used (beyond "tracing"):

- **Per-stage traces** (prompt, output, tokens, latency, cost) tagged with
  tenant / repo / PR / agent / prompt-version / model — cost showback per
  tenant falls out for free.
- **Only sanitized content is ever traced.** The callback sits on the LLM
  client, which receives post-sanitizer input — the invariant is structural,
  and a CI test pins it.
- **Eval scores as first-class data:** every golden-set run (nightly + on every
  prompt/model PR) pushes per-agent precision/recall scores; dashboards show
  drift per agent, per model version.
- **Annotation queues close the flywheel:** every 👎 reaction, dismissed
  comment, and missed-defect report lands in a queue; triage converts it into
  a golden-set case. The eval gate hardens with use instead of decaying.
- **Shadow-mode A/B:** candidate prompts/models run silently against live
  traffic; promotion requires verdict-agreement and eval parity, measured in
  the same store.
- **Alerting** on the operational tells: verifier rejection-rate collapse
  (gate gone soft), agent failure rate, `dedup_degraded` frequency, token
  budget burn, p95 analysis latency.

Prompts stay **in git** behind the eval gate (ADR discipline); the
observability platform records which prompt version ran — it does not become a
second deployment path.

## 5. PII & secret redaction — layered, one choke point, audited

The PoC's core rule scales unchanged: **one sanitizer, every exit door.** LLM
calls, traces, logs, posted comments, and stored reports all carry post-
sanitizer content only. (The PoC earned this the hard way — raw secrets once
reached report JSON via the PR title; the fix was structural, not a patch.)

Production pipeline, in order:

1. **Path-level exclusion** — deny-globs (`.env*`, keys, tfstate…) drop whole
   files from context; the report says so.
2. **Deterministic secret scanning** — gitleaks-grade pattern set + entropy
   scoring. Hits are redacted *and* become confirmed findings (a committed
   credential is itself a release risk). Patterns are eval-tested: the PoC's
   own audit found 13/16 credential shapes initially missed — the secret-shape
   test suite is the regression gate.
3. **ML PII detection** — self-hosted **Microsoft Presidio** (or LLM Guard) for
   NER-based entities regex cannot catch: names, addresses, national IDs,
   IBANs, health identifiers; language packs per locale. Runs in-VPC; nothing
   is sent anywhere to be redacted.
4. **Consistent pseudonymization, not deletion** — entities map to stable
   placeholders per PR (`[EMAIL_1]`, `[PERSON_2]`) so relational reasoning
   survives ("[PERSON_2]'s token in [PERSON_2]'s test file" stays coherent).
   One-way by design: no re-identification vault — an advisory reviewer never
   needs to un-mask.
5. **Injection-pattern detection** — the same pass flags AI-reviewer
   manipulation attempts (already deterministic in the PoC; corroboration
   rules keep the false-positive rate honest).
6. **Audit trail** — every report carries the redaction log (categories ×
   counts, never values); sampled redaction QA reviews sanitizer recall like
   any other model metric.
7. **Backstops** — zero-data-retention / no-training API agreements on the
   model endpoint; VPC-private inference (Bedrock/Vertex) for tenants that
   require it; per-tenant KMS on stored artifacts.

Per-tenant redaction **policy** (strict-PII mode for regulated tenants,
custom entity types, extra deny-globs) is config, resolved at analysis time —
never code.

## 6. Quality flywheel — the compounding asset

- Feedback intake (reactions, dismissals, "missed this" reports) → annotation
  queue → golden set. Target: golden set grows by tens of cases/week during
  rollout with near-zero manual effort.
- Nightly full-eval + CI gate on every prompt/model change (exists today;
  scales to hundreds of cases and per-agent metric dashboards).
- With volume: **fine-tune the specialist tier** on the org's confirmed-
  findings corpus — org-specific review taste no off-the-shelf product ships.
- Field metrics stay the verdict (IMPLEMENTATION_PLAN.md): useful-finding
  rate, time-to-first-human-review delta, mute rate as the kill signal.

## 7. What stays advisory

The permission ceiling survives budget: the assistant comments and blocks only
where a team **opts in** via the policy engine ("required check: confirmed
blocker-severity security findings"). Default posture remains advisory —
a human makes the merge decision. That stance, plus the verifier gate, is why
reviewers keep it turned on.

## Sequencing (if budget lands tomorrow)

1. **Days:** frontier models + verifier ensemble + prompt caching (accuracy
   jump, pure config), Langfuse self-hosted properly sized.
2. **Weeks:** GitHub App + queue + Postgres/RLS + dashboard app (the Level-3
   serving layer), Presidio in the sanitizer pipeline.
3. **A quarter:** context layer (code graph, org memory, sandbox) — the moat.
4. **Continuous from day one:** the feedback→golden-set flywheel, because that
   data compounds and cannot be bought later.
