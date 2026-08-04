"""Static dashboard generator.

Reads every report JSON in the reports directory and emits ONE self-contained
HTML document (no server, no external assets, works from file://). It is the
third rendering of the same Report data that feeds the PR comment and the eval
harness — no separate data plumbing.

Design notes:
- Tokens follow the project's validated dataviz palette: a single-hue sequential
  ramp for magnitude, the reserved status palette for risk/severity state (always
  paired with an icon + label, never colour alone), warm neutrals, and light/dark
  defined at token level so the viewer's theme toggle wins in both directions.
- Data wears a monospace face, prose wears the system sans. Numbers that line up
  in columns get tabular figures.
- Charts are plain HTML/CSS rows rather than SVG: crisp text at any width,
  responsive without transform hacks, and keyboard/screen-reader friendly with a
  table fallback.
"""

from __future__ import annotations

import json
from pathlib import Path

PAGE_TITLE = "Release Readiness — Release Assistant"

# The document is assembled from three parts so the same markup can be emitted
# either as a standalone file (file:// or a static host) or as a body fragment
# for a host that supplies its own <head>/<body> skeleton.
_STYLE = """<style>
  :root {
    color-scheme: light;
    --page: #f9f9f7;
    --surface: #fcfcfb;
    --sunk: #f3f2ee;
    --ink: #0b0b0b;
    --ink-2: #52514e;
    --muted: #898781;
    --grid: #e1e0d9;
    --rail: #e6e5df;
    --border: rgba(11, 11, 11, 0.10);
    --seq: #2a78d6;
    --seq-2: #eb6834;
    --good: #0ca30c;
    --warning: #fab219;
    --serious: #ec835a;
    --critical: #d03b3b;
    --sans: system-ui, -apple-system, "Segoe UI", sans-serif;
    --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
  }
  @media (prefers-color-scheme: dark) {
    :root:where(:not([data-theme="light"])) {
      color-scheme: dark;
      --page: #0d0d0d;
      --surface: #1a1a19;
      --sunk: #141413;
      --ink: #ffffff;
      --ink-2: #c3c2b7;
      --muted: #898781;
      --grid: #2c2c2a;
      --rail: #2c2c2a;
      --border: rgba(255, 255, 255, 0.10);
      --seq: #3987e5;
      --seq-2: #d95926;
    }
  }
  :root[data-theme="dark"] {
    color-scheme: dark;
    --page: #0d0d0d;
    --surface: #1a1a19;
    --sunk: #141413;
    --ink: #ffffff;
    --ink-2: #c3c2b7;
    --muted: #898781;
    --grid: #2c2c2a;
    --rail: #2c2c2a;
    --border: rgba(255, 255, 255, 0.10);
    --seq: #3987e5;
    --seq-2: #d95926;
  }

  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--page);
    color: var(--ink);
    font: 15px/1.55 var(--sans);
    -webkit-font-smoothing: antialiased;
  }
  .wrap { max-width: 1120px; margin: 0 auto; padding: 30px 22px 72px; }

  /* ---------- header ---------- */
  .masthead {
    display: flex; align-items: flex-end; justify-content: space-between;
    gap: 16px; flex-wrap: wrap;
    padding-bottom: 14px; border-bottom: 1px solid var(--grid); margin-bottom: 26px;
  }
  h1 { font-size: 23px; line-height: 1.15; margin: 0 0 4px; letter-spacing: -0.01em; }
  .meta { font-family: var(--mono); font-size: 12px; color: var(--muted); }
  .meta b { color: var(--ink-2); font-weight: 500; }
  .theme-btn {
    border: 1px solid var(--border); background: var(--surface); color: var(--ink-2);
    border-radius: 7px; padding: 5px 12px; font: 12px var(--mono); cursor: pointer;
  }
  .theme-btn:hover { color: var(--ink); border-color: var(--muted); }
  .theme-btn:focus-visible { outline: 2px solid var(--seq); outline-offset: 2px; }

  h2 {
    font: 600 11.5px/1 var(--mono); letter-spacing: 0.09em; text-transform: uppercase;
    color: var(--muted); margin: 0 0 3px;
  }
  .h2-note { font-size: 12.5px; color: var(--ink-2); margin: 0 0 14px; }

  /* ---------- stat strip ---------- */
  .strip {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(184px, 1fr));
    gap: 1px; background: var(--grid); border: 1px solid var(--grid);
    border-radius: 12px; overflow: hidden; margin-bottom: 34px;
  }
  .stat { background: var(--surface); padding: 15px 17px 16px; }
  .stat .k {
    font: 600 10.5px/1 var(--mono); letter-spacing: 0.08em;
    text-transform: uppercase; color: var(--muted);
  }
  .stat .v {
    font-family: var(--mono); font-size: 29px; font-weight: 600; line-height: 1.1;
    font-variant-numeric: tabular-nums; margin-top: 7px; letter-spacing: -0.02em;
  }
  .stat .n { font-size: 12.5px; color: var(--ink-2); margin-top: 4px; }

  /* ---------- charts ---------- */
  .charts { display: grid; grid-template-columns: 1fr 1fr; gap: 30px; margin-bottom: 34px; }
  @media (max-width: 820px) { .charts { grid-template-columns: 1fr; } }
  .chart-rows { display: flex; flex-direction: column; gap: 9px; }
  .row { display: grid; grid-template-columns: 84px 1fr auto; gap: 11px; align-items: center; }
  .row .lbl {
    font-family: var(--mono); font-size: 11.5px; color: var(--ink-2);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .row .track {
    position: relative; height: 15px; border-radius: 4px;
    background: var(--rail); overflow: hidden; display: flex; gap: 2px;
  }
  .row .seg { height: 100%; width: 0; transition: width 620ms cubic-bezier(.22, .61, .36, 1); }
  .row .seg:first-child { border-radius: 4px 0 0 4px; }
  .row .seg:last-child { border-radius: 0 4px 4px 0; }
  .row .seg:only-child { border-radius: 4px; }
  .row .val {
    font-family: var(--mono); font-size: 12px; font-variant-numeric: tabular-nums;
    color: var(--ink-2); white-space: nowrap; min-width: 8.5ch; text-align: right;
  }
  .row .val em { font-style: normal; color: var(--muted); }
  .row:hover .lbl, .row:hover .val { color: var(--ink); }
  @media (prefers-reduced-motion: reduce) { .row .seg { transition: none; } }

  .legend { display: flex; gap: 15px; flex-wrap: wrap; margin: 13px 0 0; }
  .legend span { display: inline-flex; align-items: center; gap: 6px; font: 11.5px var(--mono); color: var(--ink-2); }
  .legend i { width: 9px; height: 9px; border-radius: 2px; flex: none; }

  .axis {
    display: flex; justify-content: space-between;
    font: 10.5px var(--mono); color: var(--muted);
    padding: 6px 0 0 95px; font-variant-numeric: tabular-nums;
  }

  /* ---------- chips ---------- */
  .chip {
    display: inline-flex; align-items: center; gap: 5px;
    font: 600 11.5px/1 var(--mono); padding: 4px 9px 4px 7px;
    border-radius: 999px; border: 1px solid var(--border); color: var(--ink-2);
    white-space: nowrap; letter-spacing: 0.02em;
  }
  .chip .dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
  .lv-low .dot, .sv-info .dot { background: var(--good); }
  .lv-medium .dot, .sv-low .dot, .sv-medium .dot { background: var(--warning); }
  .lv-high .dot, .sv-high .dot { background: var(--serious); }
  .lv-critical .dot, .sv-blocker .dot { background: var(--critical); }

  /* ---------- PR list ---------- */
  .prs { display: flex; flex-direction: column; gap: 10px; }
  details.pr {
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 11px; overflow: hidden;
  }
  details.pr[open] { border-color: var(--muted); }
  details.pr > summary {
    list-style: none; cursor: pointer; padding: 14px 17px;
    display: grid; grid-template-columns: minmax(200px, 1.6fr) 118px 165px auto;
    gap: 15px; align-items: center;
  }
  details.pr > summary::-webkit-details-marker { display: none; }
  details.pr > summary:hover { background: var(--sunk); }
  details.pr > summary:focus-visible { outline: 2px solid var(--seq); outline-offset: -2px; }
  .pr-title { font-weight: 600; line-height: 1.3; }
  .pr-title .num { font-family: var(--mono); color: var(--muted); font-weight: 500; }
  .pr-sub {
    font: 11.5px/1.5 var(--mono); color: var(--muted);
    margin-top: 4px; font-variant-numeric: tabular-nums;
  }
  .score { display: flex; align-items: center; gap: 8px; }
  .score .t { flex: 1; height: 7px; border-radius: 4px; background: var(--rail); overflow: hidden; }
  /* display:block — a bare inline span ignores width/height */
  .score .f { display: block; height: 100%; border-radius: 4px; background: var(--seq); }
  .score .n {
    font: 12px var(--mono); font-variant-numeric: tabular-nums;
    color: var(--ink-2); min-width: 6ch;
  }
  .counts {
    font: 12px var(--mono); color: var(--ink-2); text-align: right; white-space: nowrap;
  }

  .pr-body { border-top: 1px solid var(--grid); padding: 4px 17px 20px; }
  .sect {
    font: 600 10.5px/1 var(--mono); letter-spacing: 0.09em; text-transform: uppercase;
    color: var(--muted); margin: 18px 0 7px;
  }
  .prose { font-size: 13.5px; color: var(--ink-2); margin: 0; }
  .finding {
    border: 1px solid var(--grid); border-left: 3px solid var(--rail);
    border-radius: 0 9px 9px 0; padding: 12px 14px; margin: 9px 0; background: var(--surface);
  }
  .finding.f-blocker { border-left-color: var(--critical); }
  .finding.f-high { border-left-color: var(--serious); }
  .finding.f-medium, .finding.f-low { border-left-color: var(--warning); }
  .finding.f-info { border-left-color: var(--muted); }
  .finding .head { display: flex; gap: 9px; align-items: center; flex-wrap: wrap; }
  .finding .t { font-weight: 600; font-size: 14px; }
  .finding .loc { font: 11.5px var(--mono); color: var(--muted); }
  .finding pre {
    background: var(--sunk); border: 1px solid var(--grid); border-radius: 7px;
    padding: 9px 11px; font: 12px/1.5 var(--mono); overflow-x: auto; margin: 9px 0 0;
  }
  .finding p { font-size: 13.5px; color: var(--ink-2); margin: 8px 0 0; }
  .finding p b { color: var(--ink); font-weight: 600; }
  .verif { font: 11.5px var(--mono); color: var(--muted); margin-top: 8px; }
  .rejected { margin: 0; padding-left: 18px; font-size: 13px; color: var(--ink-2); }
  .rejected li { margin: 5px 0; }
  .kv { font: 11.5px/1.7 var(--mono); color: var(--muted); }

  .banner {
    border: 1px solid var(--critical); background: var(--sunk); border-radius: 9px;
    padding: 10px 14px; margin: 14px 0 0; font-size: 13.5px;
    display: flex; gap: 9px; align-items: baseline;
  }
  .banner .i { color: var(--critical); font-weight: 700; }

  table.data { border-collapse: collapse; width: 100%; font: 12px var(--mono); margin-top: 10px; }
  table.data th, table.data td {
    text-align: left; padding: 5px 9px; border-bottom: 1px solid var(--grid);
    font-variant-numeric: tabular-nums;
  }
  table.data th { color: var(--muted); font-weight: 600; }
  details.tbl > summary {
    font: 11.5px var(--mono); color: var(--muted); cursor: pointer; margin-top: 12px;
  }
  details.tbl > summary:hover { color: var(--ink-2); }

  .empty { text-align: center; color: var(--muted); padding: 52px 0; font-family: var(--mono); }
  footer {
    margin-top: 34px; padding-top: 14px; border-top: 1px solid var(--grid);
    font: 11.5px/1.7 var(--mono); color: var(--muted);
  }
</style>"""

_BODY = """<div class="wrap">
  <header class="masthead">
    <div>
      <h1>Release Readiness</h1>
      <div class="meta" id="meta"></div>
    </div>
    <button class="theme-btn" onclick="toggleTheme()" aria-label="Switch colour theme">◐ theme</button>
  </header>

  <section class="strip" id="strip" aria-label="Release summary"></section>

  <div class="charts">
    <section aria-labelledby="h-risk">
      <h2 id="h-risk">Risk by pull request</h2>
      <p class="h2-note">Severity-weighted score of findings that survived verification.</p>
      <div class="chart-rows" id="c-risk"></div>
      <div class="axis"><span>0</span><span>50</span><span>100</span></div>
    </section>

    <section aria-labelledby="h-tokens">
      <h2 id="h-tokens">Token usage by pull request</h2>
      <p class="h2-note">Input versus generated tokens, with estimated cost at paid-tier prices.</p>
      <div class="chart-rows" id="c-tokens"></div>
      <div class="legend">
        <span><i style="background:var(--seq)"></i>input</span>
        <span><i style="background:var(--seq-2)"></i>output</span>
      </div>
      <details class="tbl"><summary>Show as table</summary><div id="t-tokens"></div></details>
    </section>
  </div>

  <section aria-labelledby="h-stage" style="margin-bottom:34px">
    <h2 id="h-stage">Token usage by agent</h2>
    <p class="h2-note">Each pull request wakes up to seven agents — six specialists, then the
      verification gate that adjudicates what they found. Totalled across every analysis.</p>
    <div class="chart-rows" id="c-stage"></div>
    <div class="legend">
      <span><i style="background:var(--seq)"></i>specialist agent</span>
      <span><i style="background:var(--seq-2)"></i>verification gate — what filtering false positives costs</span>
    </div>
  </section>

  <section aria-labelledby="h-prs">
    <h2 id="h-prs">Pull requests</h2>
    <p class="h2-note">Ranked by risk. Expand a row for findings, evidence, and verifier decisions.</p>
    <div class="prs" id="prs"></div>
  </section>

  <footer>
    Generated by Release Assistant (PoC) · advisory only — a human makes the merge decision ·
    cost estimated at paid-tier list prices (free-tier actual: $0).
  </footer>
</div>
<script id="report-data" type="application/json">__DATA__</script>
<script>
function toggleTheme() {
  const root = document.documentElement;
  const dark = root.dataset.theme
    ? root.dataset.theme === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
}

const esc = s => String(s ?? "").replace(/[&<>"']/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, f = 0) => { const n = Number(v); return Number.isFinite(n) ? n : f; };
const fmt = n => num(n).toLocaleString();

const reports = JSON.parse(document.getElementById("report-data").textContent)
  .sort((a, b) => num(b.risk_score) - num(a.risk_score));

const LEVEL_ICON = { low: "✓", medium: "▲", high: "◆", critical: "⛔" };
const SEV_ORDER = ["blocker", "high", "medium", "low", "info"];
const ACTIVE = f => f.verdict === "confirmed" || f.verdict === "uncertain";
const levelVar = lv => ({ low: "--good", medium: "--warning", high: "--serious", critical: "--critical" }[lv] || "--muted");

function levelChip(level) {
  const k = String(level ?? "").toLowerCase();
  return `<span class="chip lv-${esc(k)}"><span class="dot"></span>${LEVEL_ICON[k] || ""} ${esc(k.toUpperCase())}</span>`;
}
function sevChip(sev) {
  const k = String(sev ?? "").toLowerCase();
  return `<span class="chip sv-${esc(k)}"><span class="dot"></span>${esc(k)}</span>`;
}
function prLabel(r) { return `#${num(r.pr_number)}`; }

/* ---------------------------------------------------------------- charts */
/* One bar row: label, a track of one or more segments, a value read-out.
   Widths are applied after paint so the bars grow from zero.               */
function barRows(target, items) {
  const el = document.getElementById(target);
  el.innerHTML = items.map(it => `
    <div class="row" title="${esc(it.tip || "")}">
      <span class="lbl">${esc(it.label)}</span>
      <span class="track" role="img" aria-label="${esc(it.aria || it.tip || it.label)}">
        ${it.segments.map(s => `<span class="seg" data-w="${s.pct}" style="background:var(${s.color})"></span>`).join("")}
      </span>
      <span class="val">${it.value}</span>
    </div>`).join("");
  requestAnimationFrame(() => {
    el.querySelectorAll(".seg").forEach((seg, i) => {
      setTimeout(() => { seg.style.width = seg.dataset.w + "%"; }, i * 28);
    });
  });
}

if (reports.length) {
  /* risk — single measure on a fixed 0-100 scale, tinted by risk level */
  barRows("c-risk", reports.map(r => ({
    label: `${prLabel(r)} ${String(r.risk_level ?? "").toUpperCase()}`,
    segments: [{ pct: Math.max(1, Math.min(100, num(r.risk_score))), color: levelVar(r.risk_level) }],
    value: `${num(r.risk_score)}<em>/100</em>`,
    tip: `${r.pr_title} — ${r.risk_level} risk`,
    aria: `PR ${num(r.pr_number)}: risk ${num(r.risk_score)} of 100, ${r.risk_level}`,
  })));

  /* tokens — two series (input, output) sharing one scale */
  const maxTok = Math.max(...reports.map(r => num(r.usage?.total_tokens)), 1);
  const byTokens = [...reports].sort((a, b) => num(b.usage?.total_tokens) - num(a.usage?.total_tokens));
  barRows("c-tokens", byTokens.map(r => {
    const i = num(r.usage?.input_tokens), o = num(r.usage?.output_tokens);
    return {
      label: prLabel(r),
      segments: [
        { pct: (i / maxTok) * 100, color: "--seq" },
        { pct: (o / maxTok) * 100, color: "--seq-2" },
      ],
      value: `${fmt(i + o)}<em> · $${num(r.usage?.est_cost_usd).toFixed(3)}</em>`,
      tip: `${r.pr_title} — ${fmt(i)} in / ${fmt(o)} out`,
      aria: `PR ${num(r.pr_number)}: ${fmt(i)} input tokens, ${fmt(o)} output tokens`,
    };
  }));

  document.getElementById("t-tokens").innerHTML = `
    <table class="data"><thead><tr>
      <th>PR</th><th>input</th><th>output</th><th>total</th><th>est. cost</th>
    </tr></thead><tbody>
    ${byTokens.map(r => `<tr>
      <td>${prLabel(r)}</td>
      <td>${fmt(r.usage?.input_tokens)}</td>
      <td>${fmt(r.usage?.output_tokens)}</td>
      <td>${fmt(r.usage?.total_tokens)}</td>
      <td>$${num(r.usage?.est_cost_usd).toFixed(4)}</td></tr>`).join("")}
    </tbody></table>`;

  /* agents — aggregate spend per agent, ranked */
  const stages = {};
  for (const r of reports) {
    for (const [stage, n] of Object.entries(r.usage?.per_agent || {})) {
      stages[stage] = (stages[stage] || 0) + num(n);
    }
  }
  const ranked = Object.entries(stages).sort((a, b) => b[1] - a[1]);
  const maxStage = Math.max(...ranked.map(s => s[1]), 1);
  const grandTotal = ranked.reduce((n, s) => n + s[1], 0) || 1;
  barRows("c-stage", ranked.map(([stage, n]) => ({
    label: stage.replace("agent:", ""),
    segments: [{ pct: (n / maxStage) * 100, color: stage === "verifier" ? "--seq-2" : "--seq" }],
    value: `${fmt(n)}<em> · ${((n / grandTotal) * 100).toFixed(0)}%</em>`,
    tip: `${stage}: ${fmt(n)} tokens`,
    aria: `${stage}: ${fmt(n)} tokens, ${((n / grandTotal) * 100).toFixed(0)} percent of total`,
  })));
}

/* ------------------------------------------------------------ stat strip */
const all = reports.flatMap(r => (r.findings || []).filter(ACTIVE));
const rejected = reports.reduce((n, r) => n + (r.findings || []).filter(f => f.verdict === "rejected").length, 0);
const tokens = reports.reduce((n, r) => n + num(r.usage?.total_tokens), 0);
const cost = reports.reduce((n, r) => n + num(r.usage?.est_cost_usd), 0);
const worst = reports[0];
const sevCount = {};
for (const f of all) sevCount[f.severity] = (sevCount[f.severity] || 0) + 1;
const sevText = SEV_ORDER.filter(s => sevCount[s]).map(s => `${sevCount[s]} ${s}`).join(" · ") || "none";
const repoNames = [...new Set(reports.map(r => r.repo))];
const kept = all.length + rejected;

document.getElementById("meta").innerHTML = reports.length
  ? `<b>${esc(repoNames.length === 1 ? repoNames[0] : repoNames.length + " repositories")}</b>
     · ${reports.length} pull requests · model ${esc(worst?.usage?.model ?? "—")}
     · ${esc(new Date().toLocaleString())}`
  : "no analyses yet";

document.getElementById("strip").innerHTML = reports.length ? `
  <div class="stat"><div class="k">Release risk</div>
    <div class="v">${levelChip(worst.risk_level)}</div>
    <div class="n">driven by PR #${num(worst.pr_number)}</div></div>
  <div class="stat"><div class="k">Needs attention</div>
    <div class="v">${all.length}</div><div class="n">${esc(sevText)}</div></div>
  <div class="stat"><div class="k">Noise removed before you saw it</div>
    <div class="v">${rejected}</div>
    <div class="n">${kept ? Math.round((rejected / kept) * 100) : 0}% of what the agents proposed was rejected by the verification gate</div></div>
  <div class="stat"><div class="k">Tokens · cost</div>
    <div class="v">${fmt(tokens)}</div>
    <div class="n">$${cost.toFixed(4)} total · $${(cost / reports.length).toFixed(4)} per PR</div></div>` : "";

/* -------------------------------------------------------------- PR cards */
function findingBlock(f) {
  const sev = String(f.severity ?? "").toLowerCase();
  const loc = esc(f.file) + (f.line ? `:${num(f.line)}` : "");
  return `<article class="finding f-${esc(sev)}">
    <div class="head">${sevChip(sev)}
      <span class="t">${esc(f.title)}</span>
      <span class="loc">${loc}</span>
      <span class="chip">${esc(f.agent)}</span>
      <span class="chip">${esc(f.verdict || "—")}</span></div>
    ${f.snippet && String(f.snippet).trim() ? `<pre>${esc(String(f.snippet).trim().slice(0, 600))}</pre>` : ""}
    <p><b>Why:</b> ${esc(f.explanation)}</p>
    <p><b>Fix:</b> ${esc(f.recommendation)}</p>
    ${f.verification_reason ? `<div class="verif">verified: ${esc(f.verification_reason)}</div>` : ""}
  </article>`;
}

document.getElementById("prs").innerHTML = reports.length === 0
  ? `<div class="empty">No reports yet — run <code>release-assistant demo</code> first.</div>`
  : reports.map(r => {
    const active = (r.findings || []).filter(ACTIVE);
    const rej = (r.findings || []).filter(f => f.verdict === "rejected");
    const c = {};
    for (const f of active) c[f.severity] = (c[f.severity] || 0) + 1;
    const counts = SEV_ORDER.filter(s => c[s]).map(s => `${c[s]} ${s}`).join(" · ") || "clean";
    const reds = (r.redactions || []).map(x => `${x.label}×${x.count}`).join(", ");
    const failed = Object.entries(r.agents_failed || {});
    return `<details class="pr">
      <summary>
        <div>
          <div class="pr-title"><span class="num">#${num(r.pr_number)}</span> ${esc(r.pr_title)}</div>
          <div class="pr-sub">${esc(r.repo)} · ${r.ticket ? "ticket " + esc(r.ticket.id) : "no linked ticket"}
            · ${fmt(r.usage?.total_tokens)} tokens · $${num(r.usage?.est_cost_usd).toFixed(4)}</div>
        </div>
        <div>${levelChip(r.risk_level)}</div>
        <div class="score">
          <span class="t"><span class="f" style="width:${Math.max(0, Math.min(100, num(r.risk_score)))}%"></span></span>
          <span class="n">${num(r.risk_score)}/100</span>
        </div>
        <div class="counts">${esc(counts)}</div>
      </summary>
      <div class="pr-body">
        ${(r.injection_signals || []).length ? `<div class="banner"><span class="i">⚠</span>
          <span>Manipulation attempt detected: this pull request contains text aimed at automated review tooling.
          The agent ignored it — reviewers should not.</span></div>` : ""}
        ${failed.length ? `<div class="banner"><span class="i">⚠</span>
          <span>Agent failure — coverage incomplete:
          ${esc(failed.map(([k, v]) => `${k} (${v})`).join("; "))}</span></div>` : ""}
        <div class="sect">Summary</div>
        <p class="prose">${esc(r.summary)}</p>
        ${active.length ? `<div class="sect">Findings · ${active.length}</div>${active.map(findingBlock).join("")}` : ""}
        ${rej.length ? `<div class="sect">Rejected by the verifier · ${rej.length}</div>
          <ul class="rejected">${rej.map(f =>
            `<li><b>${esc(f.title)}</b> <span class="loc">${esc(f.file)}</span> — ${esc(f.verification_reason || "")}</li>`
          ).join("")}</ul>` : ""}
        <div class="sect">Run detail</div>
        <div class="kv">
          agents: ${esc((r.agents_run || []).join(", ") || "none")}<br>
          ${Object.entries(r.agents_skipped || {}).map(([k, v]) => `skipped ${esc(k)} — ${esc(v)}`).join("<br>") || ""}
          ${Object.keys(r.agents_skipped || {}).length ? "<br>" : ""}
          ${reds ? `redacted before transmission: ${esc(reds)}<br>` : ""}
          ${(r.excluded_files || []).length ? `excluded by policy: ${esc(r.excluded_files.join(", "))}<br>` : ""}
          ${fmt(r.usage?.total_tokens)} tokens · $${num(r.usage?.est_cost_usd).toFixed(4)} est.
        </div>
      </div>
    </details>`;
  }).join("");
</script>
"""


def _document(payload: str, *, fragment: bool) -> str:
    """Assemble the page. `fragment` omits the doctype/head/body skeleton for a
    host that supplies its own (the styles and scripts still travel with it)."""
    body = _BODY.replace("__DATA__", payload)
    if fragment:
        return f"<title>{PAGE_TITLE}</title>\n{_STYLE}\n{body}"
    return (
        '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{PAGE_TITLE}</title>\n{_STYLE}\n</head>\n<body>\n{body}</body>\n</html>\n"
    )


def load_reports(reports_dir: str | Path = "reports") -> list[dict]:
    """Every valid report in the directory, schema-validated."""
    from .core.schemas import Report

    reports, skipped = [], []
    for path in sorted(Path(reports_dir).glob("*.json")):
        try:
            # Validate rather than trust: a hand-edited or foreign-schema report
            # must not reach the template.
            reports.append(Report.model_validate(json.loads(path.read_text())).model_dump(mode="json"))
        except Exception as exc:
            skipped.append(f"{path.name}: {type(exc).__name__}")
    if skipped:
        print(f"dashboard: skipped {len(skipped)} unreadable report(s): {'; '.join(skipped)}")
    return reports


def generate_dashboard(
    reports_dir: str | Path = "reports",
    out_path: str | Path = "dashboard/index.html",
    fragment: bool = False,
) -> Path:
    reports = load_reports(reports_dir)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Escape the structural characters, not just "</": "<!--<script>" also
    # escapes the script-data context and would swallow the render script.
    # \uXXXX escapes are valid inside JSON strings and JSON.parse back identically.
    payload = (
        json.dumps(reports)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    out.write_text(_document(payload, fragment=fragment))
    return out
