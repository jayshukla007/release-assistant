# Design decisions (ADRs)

Each entry: the decision, the alternatives considered, and why. These are the "trade-offs
and design decisions" of the case study, in engineering-record form.

---

## ADR-1 — LangGraph for orchestration; explicitly not CrewAI

**Decision:** deterministic LangGraph state graph; LLM judgment only inside analyzer/verifier nodes.

**Alternatives:** CrewAI (role-playing autonomous agents), plain Python, Google ADK.

**Why:** our product promise is *trustworthiness*. CrewAI's paradigm — agents negotiating
control flow — makes runs non-reproducible, token costs unpredictable, and evals unstable;
that is exactly wrong for a tool whose output gates releases. LangGraph gives an explicit
state machine (auditable, diagrammable, checkpointable) while keeping model judgment
sandboxed in nodes. Plain Python could carry a pipeline this size (honest caveat), but
LangGraph adds conditional routing, a self-documenting graph, callback-based observability,
and ecosystem legibility at near-zero cost. ADK is the on-brand Google alternative;
LangGraph is more mature and vendor-neutral.

## ADR-2 — Free-tier Gemini behind a vendor-portable client

**Decision:** `gemini-2.5-flash` via AI Studio free tier; all model access through
LangChain's `init_chat_model` behind an `LLMClient` protocol.

**Why:** the PoC must cost $0 to run and be runnable by anyone. Flash is genuinely strong at
code analysis, and the free tier's ~10 req/min shapes one design choice we'd want anyway:
analyzer concurrency as a config knob. Vendor swap = 3 lines of config + `pip install` +
**a passed eval run** (ADR-5) — the eval gate, not the abstraction, is what makes swaps safe.

**Trade-off accepted:** free-tier inputs may be used by Google for improvement. Acceptable
for public demo repos only; production uses paid/Vertex tier (GOVERNANCE.md).

## ADR-3 — Deterministic routing and scoring (no LLM in control flow)

**Decision:** which analyzers run, and the risk score, are plain code.

**Alternative:** an LLM "planner" node choosing analyzers; LLM-generated risk scores.

**Why:** reproducibility and cost. Path rules (migrations → migration analyzer; no ticket →
skip alignment + flag) cover routing with zero tokens and zero variance. A numeric score
produced by an LLM would be unauditable; a severity-weighted sum is explainable to the
person whose PR is being scored. The same logic makes eval results stable enough to be a
regression gate.

## ADR-4 — A dedicated adversarial verification pass

**Decision:** every LLM finding is adjudicated (confirmed/rejected/uncertain) by a skeptical
second call before humans see it; rejected candidates stay visible in the report as the
false-positive filter at work.

**Why:** false positives are the #1 adoption killer for review bots — engineers mute noisy
tools within a week. Spending one extra LLM call per PR to kill nitpicks is the cheapest
trust purchase available. Fail-safe direction matters: a failed verifier downgrades findings
to *uncertain* rather than promoting them to confirmed.

## ADR-5 — The golden set is the quality gate, not a demo prop

**Decision:** 7 seeded PRs with expected findings (`evals/golden.yaml`), scored for
precision/recall, with a clean-PR false-positive control; `release-assistant eval` exits
non-zero below thresholds. Every prompt/model/vendor change must re-run it.

**Why:** "functional trustworthiness" must be a number, not a vibe. The golden set turns
prompt engineering from art into regression-tested engineering, and turns the vendor
question ("are we locked in?") into a process answer ("swap + eval").

## ADR-6 — Lightweight regex sanitizer by default; LLM Guard as the hardening path

**Decision:** the sanitizer is an interface; the default engine is deterministic
regex/pattern-based (zero ML deps, <1ms, demo-reliable). LLM Guard (Presidio/detect-secrets/
DeBERTa classifiers) is the documented production engine behind the same interface.

**Why:** the PoC optimizes for reproducibility and a small install; the ML engines add
GB-scale dependencies and latency. Prompt-injection defense does not rest on the classifier
anyway (GOVERNANCE.md): it rests on blast-radius limitation and data/instruction separation.

## ADR-7 — Static HTML dashboard; deliberately no web app

**Decision:** one self-contained generated HTML file; no server, no build chain, no auth.

**Why:** the dashboard is a *rendering* of report JSON, and the release-level aggregation is
the one thing a PR comment can't show. A React app would add a build pipeline and deploy
surface to a PoC that needs neither; a static file works from `file://`, publishes to GitHub
Pages, and screenshots directly into the exec deck.

## ADR-8 — GitHub-only for the PoC; platform abstraction instead of platform breadth

**Decision:** GitHub PRs + Issues as the ticket source; `RepoProvider` protocol as the
GitLab/Jira seam.

**Why:** one account, one token, the best-documented API, and PRs double as demo +
distribution (the Action). Building the GitLab adapter now would prove nothing the interface
doesn't already prove — it's ~a day of endpoint mapping when needed.

## ADR-9 — Tickets analyzed as first-class input (the differentiator)

**Decision:** the linked ticket's text joins the analysis context, and a dedicated alignment
analyzer compares stated intent against the actual diff (scope creep, missing scope,
contradictions).

**Why:** per-line code review is a crowded market (Copilot, CodeRabbit). Cross-artifact
reasoning — "the ticket says text-only, the diff loosens auth" — is where a *release*
assistant differs from a *code* reviewer, and it requires nothing more than treating the
ticket as data.

## ADR-10 — Fail-open observability, first-party accounting

**Decision:** token/cost accounting is computed from API usage metadata inside the app;
Langfuse tracing attaches only when configured and can never break a run.

**Why:** cost-per-PR is a headline number for the business case — it must not depend on a
third-party service being reachable. Tracing answers a different question (what exactly did
the agent do) and earns its place as the production quality-monitoring story.
