# Architecture

## System overview

One engine, three thin entry points. All value lives in `release_assistant/core`; the CLI,
GitHub Action, and webhook server only decide where the PR reference comes from and where
the report goes.

```mermaid
flowchart TB
    subgraph triggers["Entry points"]
        CLI["CLI<br/>analyze / demo / eval"]
        GHA["GitHub Action<br/>runs the CLI in CI"]
        SRV["Webhook server<br/>FastAPI, HMAC-verified"]
    end
    subgraph engine["Core engine — service.analyze_pr()"]
        P["Provider<br/>GitHub or local fixtures<br/>GitLab/Jira: same interface"]
        SAN["Sanitizer<br/>single choke point<br/>secrets, PII, injection"]
        RT["Router<br/>deterministic rules"]
        AN["6 specialist agents<br/>Correctness, Security, Test Coverage,<br/>API Compatibility, Database, Release Manager"]
        VF["Verification Gate<br/>adjudicates every candidate"]
        AG["Aggregator<br/>deterministic risk score"]
        PUB["Publisher<br/>line-anchored review comments<br/>(opt-in, confirmed findings only)"]
    end
    subgraph outputs["Renderings of one Report JSON"]
        CMT["PR comment"]
        REV["Inline PR review"]
        TERM["Terminal"]
        DASH["Static dashboard"]
        EVAL["Eval harness"]
    end
    CLI --> P
    GHA --> P
    SRV --> P
    P --> SAN --> RT --> AN --> VF --> AG --> PUB
    AG --> CMT & TERM & DASH & EVAL
    PUB --> REV

    classDef ai fill:#e8f0fb,stroke:#2a78d6,stroke-width:2px
    class AN,VF ai
```

The highlighted nodes are the agents — the only place a model makes a judgement.
Everything else, including which agents wake up and what the risk score is, is
ordinary Python.

## The workflow (LangGraph state graph)

`sanitize → route → agents → (verify | aggregate) → aggregate → publish`

| Node | Kind | What it does |
|------|------|--------------|
| **sanitize** | deterministic | Excludes deny-listed paths; redacts secrets/PII per file *before any external transmission*; detects prompt-injection signals; emits rule-based findings (committed credential, injection attempt, truncated diff) |
| **route** | deterministic | Path/pattern rules decide which agents wake up (the migration agent only when migrations/SQL are touched, the Release Manager only when a ticket exists, none of them for docs-only PRs); emits the "no linked ticket" finding |
| **agents** | AI | The selected specialist agents run against a shared, sanitized PR context block; each returns `AgentFindings`, schema-validated at the call layer; concurrency is a config knob (sequential on the free tier); one agent failing degrades the report, never kills the run |
| **verify** | AI | The Verification Gate adjudicates every candidate finding: confirmed / rejected / uncertain. Fail-safe: if the gate itself fails, findings downgrade to *uncertain*, never silently pass as confirmed. Skipped entirely when no agent found anything |
| **aggregate** | deterministic | Severity-weighted risk score (uncertain findings at a configured fraction), risk level, deterministic executive summary, first-party token/cost accounting |
| **publish** | deterministic | Opt-in (CLI `--post-review`, server `publisher.enabled`): posts verifier-confirmed findings back to the PR as line-anchored review comments. Every anchor is verified against the diff before posting (unverifiable findings go into the review body instead — a wrongly placed comment misleads); hidden fingerprints make re-runs idempotent; the outcome — including any degradation — is recorded on the report as `Publication`, and a posting failure never kills the run. No-op when no publisher is injected |

## The agents

Seven agents, each one model call with a role, a remit, and a schema-validated output
contract. Six specialists report candidate findings; the seventh decides which of them a
human ever sees. All seven are defined in `core/agents.py` — the workflow itself contains
no prompts.

| Agent | Role it plays | Remit | Wakes up when |
|-------|---------------|-------|---------------|
| `correctness` | Correctness Analyst | logic defects introduced by the diff | any non-docs change |
| `security` | Application Security Reviewer | authorization weakened, injection risk, data newly exposed | any non-docs change |
| `testing` | Test Coverage Auditor | new behaviour shipped without tests | production code changed |
| `breaking_change` | API Compatibility Steward | contracts consumers depend on, broken | API-surface or schema files touched |
| `migration` | Database Reliability Reviewer | destructive schema changes, no backfill or rollback | migration/SQL files touched |
| `alignment` | Release Manager | does the diff match what the ticket asked for? | a ticket is linked |
| `verifier` | **Verification Gate** | adjudicates every candidate: confirmed / rejected / uncertain | any specialist found something |

Two consequences of the "wakes up when" column: a documentation-only PR costs nothing, and
a PR whose specialists all come back clean never pays for the verifier. Roughly 40% of
candidates are rejected at the gate in practice (38–43% across runs), so it earns its ~22% share of the tokens.

**Adding a specialist** is a four-line change: append an `Agent(...)` to `AGENTS` with its
role, category, trigger, and prompt; add the `Category` enum member; add golden-set cases.
The workflow, scoring, and renderers need no changes — they read `AGENTS`.

## What is deliberately *not* an agent

Fetching the PR, redacting secrets, deciding which agents wake up, assigning finding IDs,
computing the risk score, writing the summary sentence, and rendering the
comment/dashboard/report are all ordinary Python. The router in particular looks like a job
for a model and deliberately isn't — it is path and pattern matching, so it is free,
instant, and identical on every run.

That boundary is the core trustworthiness decision (DECISIONS.md, ADR-1 and ADR-3): the
same PR routes and scores identically on a re-run, so the only variance is agent judgement
— which is exactly what the golden-set eval measures.

A note on vocabulary: the **workflow** is the whole system; the **agents** are its seven
reasoning steps. They do not negotiate with each other or choose their own control flow —
that design was considered and rejected (ADR-1). Each is dispatched deterministically, and
their disagreements are settled by the Verification Gate rather than by debate.

## Data contracts

`core/schemas.py` defines the single source of truth: `Report` (findings with verdicts +
provenance, redaction log, injection signals, usage/cost, agents run/skipped). The PR
comment, terminal view, dashboard, and eval scorer are four renderings of this one JSON —
no side-channel data anywhere.

## Provider abstraction

The contracts — `RepoProvider` (`get_pr`, `post_comment`), the optional capability
`ReviewPublisher` (`post_review`, `list_posted_bodies` — kept separate so read-only
providers stay valid implementations), `PRData`, `FileDiff`, `ReviewPlan`/`ReviewResult`,
and the platform-neutral diff utilities — live in `core/types.py`, so the dependency
direction is strictly `providers → core`. Implementations: `GitHubProvider` (REST,
read-only without a token; GitHub-specific ticket-linking lives here too) and
`FixtureProvider` (local seeded PRs). A GitLab or Jira adapter implements the same
protocols against core alone — the pipeline never imports a platform SDK, and the review
fingerprint format is core's concern (providers return raw comment bodies; core extracts
its own markers). Repo + PR number are **runtime
arguments**, tokens are env vars, model choice is config: pointing the agent at a different
repo/platform/model never touches `core/`.

## LLM access layer

`core/llm.py`: the pipeline depends on an `LLMClient` protocol. `ChatModelClient` implements
it via LangChain's `init_chat_model`, giving vendor portability (Gemini today; Anthropic /
OpenAI / Vertex / Ollama by config). Each call returns `(validated_object, UsageRecord)` —
token accounting is first-party. Retry with exponential backoff on rate limits; structured-
output parse failures retry. Langfuse callbacks attach when configured and **fail open**:
observability is never a runtime dependency.

## Failure model

| Failure | Behavior |
|---------|----------|
| One agent errors after retries | Recorded in `agents_failed` (distinct from by-design skips), removed from `agents_run`, rendered as a warning in comment/terminal/dashboard |
| Verifier errors | All candidates downgraded to *uncertain* with the reason attached |
| Rate limit (free tier) | Backoff up to ~60s per retry; sequential mode keeps within ~10 req/min |
| Diff exceeds size cap | Truncated with an explicit medium-severity "analysis is partial" finding |
| Langfuse down / unconfigured | Analysis proceeds untraced |
| Malformed webhook signature | 401 (fail-closed when a secret is configured) |

## Scaling model (what changes on a paid tier / at org scale)

- `llm.max_concurrency > 1` → agents fan out in parallel (same code path, asyncio semaphore)
- Very large PRs → chunked per-file analysis with a map-reduce aggregation step (planned,
  Level-2 in IMPLEMENTATION_PLAN.md); the PoC truncates with an explicit finding instead of
  silently degrading
- Webhook bursts → the server shape gains a queue (Pub/Sub + workers) at Level 3;
  the engine itself is stateless and horizontally scalable
