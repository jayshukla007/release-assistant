# Architecture

## System overview

One engine, three thin entry points. All value lives in `release_assistant/core`; the CLI,
GitHub Action, and webhook server only decide where the PR reference comes from and where
the report goes.

```mermaid
flowchart TB
    subgraph triggers [Entry points]
        CLI[CLI\nanalyze / demo / eval]
        GHA[GitHub Action\nruns the CLI in CI]
        SRV[Webhook server\nFastAPI, HMAC-verified]
    end
    subgraph engine [Core engine — service.analyze_pr]
        P[Provider\nGitHub | fixtures\nGitLab/Jira: same interface]
        SAN[Sanitizer\nsingle choke point\nsecrets · PII · injection]
        RT[Router\ndeterministic rules]
        AN[Analyzers ×6\nLLM structured output]
        VF[Verifier\nadversarial gate]
        AG[Aggregator\ndeterministic risk score]
    end
    subgraph outputs [Renderings of one Report JSON]
        CMT[PR comment]
        TERM[Terminal]
        DASH[Static dashboard]
        EVAL[Eval harness]
    end
    CLI --> P
    GHA --> P
    SRV --> P
    P --> SAN --> RT --> AN --> VF --> AG
    AG --> CMT & TERM & DASH & EVAL
```

## The pipeline (LangGraph state graph)

`sanitize → route → analyze → (verify | aggregate) → aggregate`

| Node | Kind | What it does |
|------|------|--------------|
| **sanitize** | deterministic | Excludes deny-listed paths; redacts secrets/PII per file *before any external transmission*; detects prompt-injection signals; emits rule-based findings (committed credential, injection attempt, truncated diff) |
| **route** | deterministic | Path/pattern rules decide which analyzers run (migration analyzer only when migrations/SQL are touched, alignment only when a ticket exists, everything skipped for docs-only PRs); emits the "no linked ticket" finding |
| **analyze** | LLM | Selected analyzers run with a shared, sanitized PR context block; structured output (`AnalyzerOutput`) is schema-validated at the call layer; concurrency is a config knob (sequential on the free tier); an analyzer failure degrades to a "skipped" note, never kills the run |
| **verify** | LLM | A skeptical second pass adjudicates every candidate finding: confirmed / rejected / uncertain. Fail-safe: if the verifier itself fails, findings downgrade to *uncertain*, never silently pass as confirmed. Skipped entirely when there are no LLM findings |
| **aggregate** | deterministic | Severity-weighted risk score (uncertain findings at a configured fraction), risk level, deterministic executive summary, first-party token/cost accounting |

**Where the LLM is and isn't:** control flow, routing, scoring, and summaries are plain
code — reproducible and free. LLM judgment is confined to two node types with
schema-validated outputs. This is the core trustworthiness decision (see DECISIONS.md).

## Data contracts

`core/schemas.py` defines the single source of truth: `Report` (findings with verdicts +
provenance, redaction log, injection signals, usage/cost, analyzers run/skipped). The PR
comment, terminal view, dashboard, and eval scorer are four renderings of this one JSON —
no side-channel data anywhere.

## Provider abstraction

The contracts — `RepoProvider` (`get_pr`, `post_comment`), `PRData`, `FileDiff`, and the
platform-neutral diff utilities — live in `core/types.py`, so the dependency direction is
strictly `providers → core`. Implementations: `GitHubProvider` (REST, read-only without a
token; GitHub-specific ticket-linking lives here too) and `FixtureProvider` (local seeded
PRs). A GitLab or Jira adapter implements the same protocol against core alone — the
pipeline never imports a platform SDK. Repo + PR number are **runtime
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
| One analyzer errors after retries | Recorded in `analyzers_failed` (distinct from by-design skips), removed from `analyzers_run`, rendered as a warning in comment/terminal/dashboard |
| Verifier errors | All candidates downgraded to *uncertain* with the reason attached |
| Rate limit (free tier) | Backoff up to ~60s per retry; sequential mode keeps within ~10 req/min |
| Diff exceeds size cap | Truncated with an explicit medium-severity "analysis is partial" finding |
| Langfuse down / unconfigured | Analysis proceeds untraced |
| Malformed webhook signature | 401 (fail-closed when a secret is configured) |

## Scaling model (what changes on a paid tier / at org scale)

- `llm.max_concurrency > 1` → analyzers fan out in parallel (same code path, asyncio semaphore)
- Very large PRs → chunked per-file analysis with a map-reduce aggregation step (planned,
  Level-2 in IMPLEMENTATION_PLAN.md); the PoC truncates with an explicit finding instead of
  silently degrading
- Webhook bursts → the server shape gains a queue (Pub/Sub + workers) at Level 3;
  the engine itself is stateless and horizontally scalable
