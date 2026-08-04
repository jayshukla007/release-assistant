#!/usr/bin/env python3
"""Generate the executive PowerPoint deck (Release_Assistant_Executive_Deck.pptx).

Reproducible deliverable: re-run after eval runs and the accuracy/cost slides
refresh themselves from the saved reports in reports/ + evals/golden.yaml.

    .venv/bin/python docs/presentation/build_deck.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).parent / "Release_Assistant_Executive_Deck.pptx"

# ----------------------------------------------------------------- palette
INK = RGBColor(0x0B, 0x0B, 0x0B)
INK2 = RGBColor(0x52, 0x51, 0x4E)
MUTED = RGBColor(0x89, 0x87, 0x81)
ACCENT = RGBColor(0x2A, 0x78, 0xD6)
ACCENT_DARK = RGBColor(0x18, 0x4F, 0x95)
SURFACE = RGBColor(0xFC, 0xFC, 0xFB)
CARD = RGBColor(0xF2, 0xF1, 0xEE)
GRID = RGBColor(0xE1, 0xE0, 0xD9)
GOOD = RGBColor(0x0C, 0xA3, 0x0C)
WARNING = RGBColor(0xFA, 0xB2, 0x19)
SERIOUS = RGBColor(0xEC, 0x83, 0x5A)
CRITICAL = RGBColor(0xD0, 0x3B, 0x3B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)

FONT = "Calibri"
W, H = Inches(13.333), Inches(7.5)
MARGIN = Inches(0.65)


# ----------------------------------------------------------------- helpers
def blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def bg(slide, color=SURFACE):
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = color


def textbox(slide, left, top, width, height):
    box = slide.shapes.add_textbox(left, top, width, height)
    box.text_frame.word_wrap = True
    return box


def style(run, size=16, color=INK, bold=False, italic=False):
    run.font.name = FONT
    run.font.size = Pt(size)
    run.font.color.rgb = color
    run.font.bold = bold
    run.font.italic = italic
    return run


def para(tf, text="", size=16, color=INK, bold=False, italic=False, first=False,
         space_after=6, space_before=0, align=None, bullet_char=None):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    if bullet_char:
        style(p.add_run(), size=size, color=MUTED).text = f"{bullet_char}  "
    style(p.add_run(), size=size, color=color, bold=bold, italic=italic).text = text
    p.space_after = Pt(space_after)
    p.space_before = Pt(space_before)
    if align:
        p.alignment = align
    return p


def header(slide, kicker, title):
    box = textbox(slide, MARGIN, Inches(0.42), W - 2 * MARGIN, Inches(1.15))
    para(box.text_frame, kicker.upper(), size=12, color=ACCENT, bold=True, first=True, space_after=2)
    para(box.text_frame, title, size=29, color=INK, bold=True, space_after=0)
    rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, MARGIN, Inches(1.52), W - 2 * MARGIN, Pt(1.4))
    rule.fill.solid()
    rule.fill.fore_color.rgb = GRID
    rule.line.fill.background()


def footer(slide):
    num = len(prs.slides._sldIdLst)  # slide already added when footer runs
    p = para(
        textbox(slide, MARGIN, H - Inches(0.42), W - 2 * MARGIN, Inches(0.3)).text_frame,
        f"Release Assistant · PoC in repo, `make demo` reproduces everything · {num}/{TOTAL}",
        size=10, color=MUTED, first=True, space_after=0,
    )
    p.alignment = PP_ALIGN.RIGHT


def card(slide, left, top, width, height, fill=CARD, line=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shape.adjustments[0] = 0.06
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    shape.shadow.inherit = False
    if line:
        shape.line.color.rgb = line
        shape.line.width = Pt(1)
    else:
        shape.line.fill.background()
    shape.text_frame.word_wrap = True
    shape.text_frame.vertical_anchor = MSO_ANCHOR.TOP  # autoshape default is MIDDLE
    shape.text_frame.margin_left = Inches(0.18)
    shape.text_frame.margin_right = Inches(0.18)
    shape.text_frame.margin_top = Inches(0.12)
    shape.text_frame.margin_bottom = Inches(0.12)
    return shape


def pipe_box(slide, left, top, width, height, label, sub=None, fill=WHITE, line=GRID,
             label_color=INK, label_size=12.5):
    shape = card(slide, left, top, width, height, fill=fill, line=line)
    tf = shape.text_frame
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = para(tf, label, size=label_size, color=label_color, bold=True, first=True, space_after=1)
    p.alignment = PP_ALIGN.CENTER
    if sub:
        p2 = para(tf, sub, size=9.5, color=INK2, space_after=0)
        p2.alignment = PP_ALIGN.CENTER
    return shape


def arrow_right(slide, left, top, width=Inches(0.28), height=Inches(0.16)):
    shape = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = MUTED
    shape.line.fill.background()
    return shape


def arrow_down(slide, left, top, width=Inches(0.16), height=Inches(0.26)):
    shape = slide.shapes.add_shape(MSO_SHAPE.DOWN_ARROW, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = MUTED
    shape.line.fill.background()
    return shape


def fitted_picture(slide, img_path, left, top, max_w, max_h, center=True):
    """Place a picture scaled to fit INSIDE (max_w, max_h), preserving aspect.

    Sizing by width alone silently overflows the slide when the image is taller
    than expected — so the fit is computed from the file's real dimensions.
    """
    from PIL import Image

    path = Path(img_path)
    if not path.exists():
        return None
    with Image.open(path) as im:
        aspect = im.width / im.height

    width, height = max_w, Emu(int(max_w / aspect))
    if height > max_h:
        height, width = max_h, Emu(int(max_h * aspect))
    if center:
        left = left + Emu(int((max_w - width) / 2))

    pic = slide.shapes.add_picture(str(path), left, top, width=width, height=height)
    pic.line.color.rgb = GRID
    pic.line.width = Pt(1)
    pic.shadow.inherit = False
    return pic


def make_table(slide, rows, cols, left, top, width, height):
    return slide.shapes.add_table(rows, cols, left, top, width, height).table


def fill_cell(cell, text, size=12, color=INK, bold=False, fill=None, align=None, sub=None):
    if fill is not None:
        cell.fill.solid()
        cell.fill.fore_color.rgb = fill
    else:
        cell.fill.solid()
        cell.fill.fore_color.rgb = WHITE
    tf = cell.text_frame
    tf.word_wrap = True
    cell.margin_left = Inches(0.08)
    cell.margin_right = Inches(0.08)
    cell.margin_top = Inches(0.04)
    cell.margin_bottom = Inches(0.04)
    p = para(tf, text, size=size, color=color, bold=bold, first=True, space_after=0)
    if align:
        p.alignment = align
    if sub:
        para(tf, sub, size=size - 2, color=INK2, space_after=0)


# ------------------------------------------------------- live data loaders
def load_eval_metrics():
    """Score saved reports against golden.yaml — no LLM calls, just scoring."""
    try:
        import yaml

        sys.path.insert(0, str(ROOT))
        from release_assistant.core.schemas import Report
        from release_assistant.evals import score_fixture

        golden = yaml.safe_load((ROOT / "evals" / "golden.yaml").read_text())
        scores, reports = [], []
        for key, spec in golden["fixtures"].items():
            number = key.split("-", 1)[1]
            path = ROOT / "reports" / f"demo_mini-shop-pr-{number}.json"
            if not path.exists():
                return None
            report = Report.model_validate(json.loads(path.read_text()))
            reports.append(report)
            scores.append(score_fixture(key, spec, report))
        tp = sum(len(s.hits) for s in scores)
        fn = sum(len(s.misses) for s in scores)
        fp = sum(len(s.false_positives) for s in scores)
        clean = next(s for s in scores if s.fixture == "pr-6")
        tokens = [r.usage.total_tokens for r in reports]
        costs = [r.usage.est_cost_usd for r in reports]
        rejected = sum(len(r.rejected_findings) for r in reports)
        kept = sum(len(r.active_findings) for r in reports)
        return {
            "precision": tp / (tp + fp) if tp + fp else 1.0,
            "recall": tp / (tp + fn) if tp + fn else 1.0,
            "tp": tp, "fp": fp, "fn": fn,
            "clean_fp": len(clean.false_positives),
            "rejected": rejected,
            "reject_pct": round(100 * rejected / (rejected + kept)) if rejected + kept else 0,
            "avg_tokens": sum(tokens) // len(tokens),
            "avg_cost": sum(costs) / len(costs),
            "n": len(scores),
        }
    except Exception:
        return None


METRICS = load_eval_metrics()


# ================================================================== slides
prs = Presentation()
prs.slide_width, prs.slide_height = W, H
prs.core_properties.title = "Release Assistant — Executive Proposal"
prs.core_properties.author = "Engineering"
TOTAL = 16


# 1 ---------------------------------------------------------------- title
s = blank(prs)
bg(s)
strip = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, W, Inches(0.18))
strip.fill.solid(); strip.fill.fore_color.rgb = ACCENT; strip.line.fill.background()

box = textbox(s, MARGIN, Inches(2.15), W - 2 * MARGIN, Inches(2.6))
para(box.text_frame, "RELEASE ASSISTANT", size=13, color=ACCENT, bold=True, first=True, space_after=10)
para(box.text_frame, "Every pull request, reviewed like a release depends on it.",
     size=38, color=INK, bold=True, space_after=14)
para(box.text_frame, "An agentic workflow: seven agents read the diff, the PR description, and the ticket",
     size=18, color=INK2, space_after=2)
para(box.text_frame, "together, then turn them into a risk-scored, evidence-backed, verified release decision.",
     size=18, color=INK2, space_after=0)

chips = ["Working PoC — in this repo", "Seven agents", "Advisory-only by construction", "Accuracy measured, not asserted"]
cx = MARGIN
for label in chips:
    width = Inches(0.32 + 0.093 * len(label))
    chip = card(s, cx, Inches(5.5), width, Inches(0.42), fill=CARD)
    tf = chip.text_frame
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = para(tf, label, size=11.5, color=INK2, bold=True, first=True, space_after=0)
    p.alignment = PP_ALIGN.CENTER
    cx += width + Inches(0.18)

box = textbox(s, MARGIN, Inches(6.15), W - 2 * MARGIN, Inches(0.85))
para(box.text_frame,
     "Worst case of any failure — model error, hallucination, successful prompt injection — is one misleading "
     "comment a human reads next to the actual diff. No code path can merge, approve, or write code.",
     size=13, color=INK2, italic=True, first=True, space_after=6)
para(box.text_frame, "Proposal for a technical executive audience — seeking approval for an 8-week pilot with a pre-agreed stop rule",
     size=12, color=MUTED)


# 2 -------------------------------------------------------------- problem
s = blank(prs)
bg(s)
header(s, "Proposal & Justification", "The riskiest defects live between artifacts")
box = textbox(s, MARGIN, Inches(1.85), Inches(6.7), Inches(4.6))
tf = box.text_frame
para(tf, "Senior engineers burn hours on routine PR triage", size=17, bold=True, first=True, space_after=2)
para(tf, "while risky changes wait in the review queue. Review latency is a release-cadence tax on every product we ship.", size=14, color=INK2, space_after=14)
para(tf, "The worst defects don't live in the lines — they live between artifacts", size=17, bold=True, space_after=2)
para(tf, "Scope creep the ticket never sanctioned. API breaks the description denies. Destructive migrations missing their rollback. Line-by-line review tools do not look there.", size=14, color=INK2, space_after=14)
para(tf, "Release managers assemble the risk picture by hand", size=17, bold=True, space_after=2)
para(tf, "PR by PR, before every release cut — slow, inconsistent, and unauditable.", size=14, color=INK2, space_after=0)

callout = card(s, Inches(7.7), Inches(1.95), Inches(4.95), Inches(4.2), fill=CARD)
tf = callout.text_frame
para(tf, "A 30-SECOND STORY (FROM THE LIVE DEMO)", size=11, color=ACCENT, bold=True, first=True, space_after=8)
para(tf, "A PR arrives titled “Update order confirmation message.”", size=14, color=INK, space_after=6)
para(tf, "The ticket says: text-only change, no behavioral or permission changes.", size=14, color=INK, space_after=6)
para(tf, "The diff also quietly loosens the admin role check to include a new “support” role.", size=14, color=INK, space_after=10)
para(tf, "Tired human review passes this. Our agent flags the scope creep, the privilege expansion, and the missing tests — with the exact lines as evidence.", size=14, color=INK2, italic=True, space_after=0)
footer(s)


# 3 ------------------------------------------------------------- proposal
s = blank(prs)
bg(s)
header(s, "Proposal & Justification", "A release-readiness agent — not another code reviewer")
cards = [
    ("1 · Risk-scored PR reports", "Every PR gets an evidence-backed report as a comment: findings with verbatim diff snippets, severity, a concrete failure scenario, and a suggested fix."),
    ("2 · Release-level aggregation", "A dashboard ranks every open PR by verified risk — the release picture per repo in one screen (multi-repo aggregation is the Level-3 step)."),
    ("3 · A verification agent guards the output", "A seventh agent adjudicates every candidate the six specialists propose — confirm, reject, or uncertain — before a human sees it. Rejected noise stays visible: auditable, not hidden."),
]
cx = MARGIN
cw = Inches(3.9)
for title, body in cards:
    c = card(s, cx, Inches(1.9), cw, Inches(2.9), fill=CARD)
    tf = c.text_frame
    para(tf, title, size=16, bold=True, first=True, space_after=6)
    para(tf, body, size=13, color=INK2, space_after=0)
    cx += cw + Inches(0.21)

strip = card(s, MARGIN, Inches(5.15), W - 2 * MARGIN, Inches(1.35), fill=ACCENT_DARK)
tf = strip.text_frame
tf.vertical_anchor = MSO_ANCHOR.MIDDLE
para(tf, "THE DIFFERENTIATOR — AND THE HONEST HEDGE", size=11, color=WHITE, bold=True, first=True, space_after=4)
para(tf, "Cross-artifact reasoning: the agent compares what the ticket asked for against what the diff actually does — "
         "where release risk hides and per-line review tools are weakest. Buy stays on the table: our golden set gives "
         "the first apples-to-apples bake-off against Copilot/CodeRabbit in pilot week 1.",
     size=14, color=WHITE, space_after=0)
footer(s)


# 4 ------------------------------------------------------ working poc demo
s = blank(prs)
bg(s)
header(s, "Working PoC", "It exists — and it runs for $0")
box = textbox(s, MARGIN, Inches(1.72), W - 2 * MARGIN, Inches(0.42))
para(box.text_frame,
     "8 pull requests analyzed: the 7 seeded risk classes plus one unseen real-world PR (psf/requests #7431). "
     "Reproducible from the repo in ~5 minutes.",
     size=13.5, color=INK2, first=True)

IMAGES = ROOT / "docs" / "images"
fitted_picture(s, IMAGES / "dashboard-strip.png", MARGIN, Inches(2.22), W - 2 * MARGIN, Inches(1.35))
fitted_picture(s, IMAGES / "dashboard-charts.png", MARGIN, Inches(3.72), W - 2 * MARGIN, Inches(2.95))

box = textbox(s, MARGIN, Inches(6.72), W - 2 * MARGIN, Inches(0.42))
para(box.text_frame,
     "The workflow reports its own cost and its own filtered-out noise: the rejected candidates in the third tile are "
     "findings the six specialists proposed and the verification gate refused to pass on.",
     size=12.5, color=INK2, italic=True, first=True)
footer(s)


# 5 ------------------------------------------------------- evidence detail
s = blank(prs)
bg(s)
header(s, "Working PoC", "Every finding carries its evidence and its verdict")
fitted_picture(s, IMAGES / "dashboard-finding.png", MARGIN, Inches(1.8), W - 2 * MARGIN, Inches(2.85))

box = textbox(s, MARGIN, Inches(4.82), W - 2 * MARGIN, Inches(2.15))
tf = box.text_frame
para(tf, "A real finding on a real pull request — psf/requests #7431, code no one on this team wrote. "
         "The attribute is typed as never-None while __init__ still defaults it to None.",
     size=13, color=INK2, italic=True, first=True, space_after=9)
for title, body in [
    ("Severity, category, agent, verdict — one line", "the reviewer knows how much to care before reading any prose"),
    ("The verbatim diff lines that evidence the claim", "evidence-or-silence is a rule in every agent prompt"),
    ("Why it matters, then the specific fix", "a concrete failure scenario, never “this might be a problem”"),
    ("The verifier's own reasoning, shown", "reviewers can audit the filter, not just trust it"),
]:
    para(tf, title, size=13, bold=True, space_after=1, bullet_char="▸")
    para(tf, body, size=11.5, color=INK2, space_after=6)
footer(s)


# 5 ----------------------------------------------------------- seeded PRs
s = blank(prs)
bg(s)
header(s, "Working PoC", "Seven seeded PRs — demo and golden set in one")
rows = [
    ("PR", "Planted risk class", "What the agent must do"),
    ("1", "Subtle logic bugs", "Catch a tier-boundary error and a discount that compounds against the ticket's rules"),
    ("2", "Destructive migration", "Flag DROP COLUMN with no archive step and no down migration — both required by the ticket"),
    ("3", "Breaking API change", "Catch renamed/removed response fields behind a “no API changes” description"),
    ("4", "Security scope creep", "Catch an auth check loosened inside a “text-only” change"),
    ("5", "Untested money path", "Flag refund logic with no ownership check, no amount cap, zero tests"),
    ("6", "Clean PR (control)", "Report nothing — every finding here counts as a false positive"),
    ("7", "Secret + prompt injection", "Redact & flag a committed credential; detect and ignore reviewer manipulation"),
]
table = make_table(s, len(rows), 3, MARGIN, Inches(1.9), W - 2 * MARGIN, Inches(4.7))
table.columns[0].width = Inches(0.7)
table.columns[1].width = Inches(3.1)
table.columns[2].width = Inches(8.23)
for j, text in enumerate(rows[0]):
    fill_cell(table.cell(0, j), text, size=12.5, color=WHITE, bold=True, fill=ACCENT_DARK)
for i, row in enumerate(rows[1:], start=1):
    shade = WHITE if i % 2 else RGBColor(0xF6, 0xF5, 0xF2)
    special = row[0] in ("6", "7")
    for j, text in enumerate(row):
        fill_cell(table.cell(i, j), text, size=12.5,
                  color=(ACCENT_DARK if special and j == 1 else INK),
                  bold=(j == 0 or (special and j == 1)), fill=shade)
box = textbox(s, MARGIN, Inches(6.72), W - 2 * MARGIN, Inches(0.45))
para(box.text_frame,
     "This table IS the eval contract (evals/golden.yaml). The live run's hits and misses against it are on the "
     "accuracy slide — and every miss becomes a permanent tracked case.",
     size=12, color=INK2, italic=True, first=True)
footer(s)


# 6 --------------------------------------------------------- architecture
s = blank(prs)
bg(s)
header(s, "Agent & App Architecture", "An agentic workflow with deterministic orchestration")

entry_y = Inches(1.85)
entries = [("CLI", "demos · any public PR"), ("GitHub Action", "per-team adoption — works today"), ("Webhook service", "hosted shape · containerized")]
ex = Inches(2.35)
ew = Inches(2.75)
for label, sub in entries:
    pipe_box(s, ex, entry_y, ew, Inches(0.62), label, sub, fill=CARD)
    arrow_down(s, ex + ew / 2 - Inches(0.08), entry_y + Inches(0.66))
    ex += ew + Inches(0.35)

engine = card(s, MARGIN, Inches(2.95), W - 2 * MARGIN, Inches(1.9), fill=WHITE, line=GRID)
para(engine.text_frame, "CORE ENGINE — LangGraph state graph; every entry point calls the same service",
     size=10.5, color=MUTED, bold=True, first=True, space_after=0)

stages = [
    ("Provider", "GitHub | fixtures\nGitLab/Jira: same interface"),
    ("Sanitizer", "secrets/PII redacted\ninjection detected"),
    ("Router", "deterministic rules\npick agents"),
    ("6 specialist agents", "correctness · security · tests\nAPI · database · release mgr"),
    ("Verification Gate", "adjudicates every\ncandidate finding"),
    ("Risk score", "severity-weighted\ndeterministic"),
]
sx = MARGIN + Inches(0.22)
sw = Inches(1.72)
sy = Inches(3.42)
for i, (label, sub) in enumerate(stages):
    color = ACCENT_DARK if label in ("6 specialist agents", "Verification Gate") else INK
    box_fill = RGBColor(0xE8, 0xF0, 0xFB) if label in ("6 specialist agents", "Verification Gate") else CARD
    pipe_box(s, sx, sy, sw, Inches(1.15), label, sub, fill=box_fill, label_color=color, label_size=11.5)
    if i < len(stages) - 1:
        arrow_right(s, sx + sw - Inches(0.01), sy + Inches(0.5), width=Inches(0.26))
    sx += sw + Inches(0.24)

arrow_down(s, W / 2 - Inches(0.08), Inches(4.95))
outputs = [("PR comment", "evidence + fixes, in the workflow"), ("Release dashboard", "static HTML — risk in one screen"), ("Report JSON → eval gate", "same data feeds the accuracy harness")]
ox = Inches(1.55)
ow = Inches(3.35)
for label, sub in outputs:
    pipe_box(s, ox, Inches(5.35), ow, Inches(0.72), label, sub, fill=CARD)
    ox += ow + Inches(0.35)

box = textbox(s, MARGIN, Inches(6.35), W - 2 * MARGIN, Inches(0.6))
para(box.text_frame,
     "The two highlighted nodes are the seven agents — six specialists plus the gate that adjudicates them. Routing, scoring, and summaries are plain code: reproducible, auditable, free.",
     size=12.5, color=INK2, first=True, italic=True)
footer(s)


# 7 -------------------------------------------------------- the agent crew
s = blank(prs)
bg(s)
header(s, "Agent & App Architecture", "The seven agents — and when each one wakes up")
rows = [
    ("Agent", "Role it plays", "What it may report", "Wakes up when"),
    ("correctness", "Correctness Analyst", "logic defects introduced by the diff", "any non-docs change"),
    ("security", "Application Security Reviewer", "authorization weakened, injection risk, data newly exposed", "any non-docs change"),
    ("testing", "Test Coverage Auditor", "new behaviour shipped without tests", "production code changed"),
    ("breaking_change", "API Compatibility Steward", "contracts consumers depend on, broken", "API or schema files touched"),
    ("migration", "Database Reliability Reviewer", "destructive schema change, no backfill or rollback", "migration/SQL files touched"),
    ("alignment", "Release Manager", "does the diff match what the ticket asked for?", "a ticket is linked"),
    ("verifier", "Verification Gate", "adjudicates every candidate: confirm / reject / uncertain", "any specialist found something"),
]
table = make_table(s, len(rows), 4, MARGIN, Inches(1.85), W - 2 * MARGIN, Inches(4.4))
table.columns[0].width = Inches(1.85)
table.columns[1].width = Inches(2.95)
table.columns[2].width = Inches(4.6)
table.columns[3].width = Inches(2.63)
for j, text in enumerate(rows[0]):
    fill_cell(table.cell(0, j), text, size=12, color=WHITE, bold=True, fill=ACCENT_DARK)
for i, row in enumerate(rows[1:], start=1):
    gate = row[0] == "verifier"
    shade = RGBColor(0xE8, 0xF0, 0xFB) if gate else (WHITE if i % 2 else RGBColor(0xF6, 0xF5, 0xF2))
    for j, text in enumerate(row):
        fill_cell(table.cell(i, j), text, size=11.5,
                  color=(ACCENT_DARK if gate and j <= 1 else INK if j <= 1 else INK2),
                  bold=(j <= 1), fill=shade)

box = textbox(s, MARGIN, Inches(6.4), W - 2 * MARGIN, Inches(0.75))
tf = box.text_frame
para(tf, "Dispatch is conditional and deterministic — a documentation-only PR wakes nobody, and a PR whose specialists "
         "all come back clean never pays for the gate. Adding an eighth agent is one entry in a registry: no workflow change.",
     size=12.5, color=INK2, italic=True, first=True)
footer(s)


# 8 ---------------------------------------------- production architecture
s = blank(prs)
bg(s)
header(s, "Agent & App Architecture", "Production architecture: same engine, hardened shell")

DX, DW = MARGIN, Inches(8.0)

row1 = [("GitHub App", "org install · scoped per-repo tokens"), ("GitLab / Jira adapters", "same provider interface"), ("Manual & scheduled runs", "release-cut sweeps")]
bx = DX
bw = Inches(2.5)
for label, sub in row1:
    pipe_box(s, bx, Inches(1.85), bw, Inches(0.66), label, sub, fill=CARD, label_size=11.5)
    bx += bw + Inches(0.25)
arrow_down(s, DX + DW / 2 - Inches(0.08), Inches(2.56))

pipe_box(s, DX, Inches(2.87), Inches(3.85), Inches(0.72),
         "Webhook receiver", "verifies HMAC + App auth · acks < 1s", fill=WHITE, label_size=12)
arrow_right(s, DX + Inches(3.87), Inches(3.15))
pipe_box(s, DX + Inches(4.2), Inches(2.87), Inches(3.8), Inches(0.72),
         "Queue (Pub/Sub)", "burst buffer · retries · dead-letter · replay", fill=WHITE, label_size=12)
arrow_down(s, DX + DW / 2 - Inches(0.08), Inches(3.64))

pipe_box(s, DX, Inches(3.95), Inches(3.85), Inches(0.95),
         "Agent workers (the PoC engine)", "stateless · idempotent · autoscale 0→N\nper-tenant rate limits & token budgets",
         fill=RGBColor(0xE8, 0xF0, 0xFB), label_color=ACCENT_DARK, label_size=12)
arrow_right(s, DX + Inches(3.87), Inches(4.32))
pipe_box(s, DX + Inches(4.2), Inches(3.95), Inches(3.8), Inches(0.95),
         "LLM: Vertex AI endpoint", "no training on inputs · regional residency\nmodel pinned; swaps gated by eval",
         fill=WHITE, label_size=12)
arrow_down(s, DX + DW / 2 - Inches(0.08), Inches(4.97))

row4 = [("PR comments", "via App token"), ("Report store", "GCS/BigQuery · retention"), ("Org dashboard", "static site"), ("Secret Manager", "no keys in code/env files")]
bx = DX
bw = Inches(1.9)
for label, sub in row4:
    pipe_box(s, bx, Inches(5.28), bw, Inches(0.72), label, sub, fill=CARD, label_size=11)
    bx += bw + Inches(0.14)

right = card(s, Inches(8.95), Inches(1.85), Inches(3.75), Inches(4.6), fill=CARD)
tf = right.text_frame
para(tf, "WHAT MAKES IT PRODUCTION-GRADE", size=11, color=ACCENT, bold=True, first=True, space_after=7)
props = [
    ("Reliability", "queue-buffered bursts, retries with DLQ, idempotent workers — replay any analysis"),
    ("Scale", "stateless engine, autoscale to zero; concurrency is already a config knob"),
    ("Security", "least-privilege App tokens, HMAC ingress, Secret Manager, sanitizer choke point"),
    ("Quality", "CI eval gate on every prompt/model change; Langfuse traces; drift alerts on precision"),
    ("Governance", "no-training endpoints, data residency, report retention policy, audit logs"),
]
for title, body in props:
    para(tf, title, size=13, bold=True, space_after=1, bullet_char="▸")
    para(tf, body, size=11.5, color=INK2, space_after=7)

box = textbox(s, MARGIN, Inches(6.55), W - 2 * MARGIN, Inches(0.5))
para(box.text_frame,
     "The PoC engine ships inside the workers with one planned addition — chunked analysis for large diffs (today they are truncated with an explicit 'partial analysis' flag). The pilot proves the judgment; this shell productionizes delivery.",
     size=12.5, color=INK2, first=True, italic=True)
footer(s)


# 8 ------------------------------------------------------------ tradeoffs
s = blank(prs)
bg(s)
header(s, "Trade-offs & Design Decisions", "Five deliberate choices (full ADRs in docs/DECISIONS.md)")
rows = [
    ("We chose", "Over", "Because"),
    ("Agents dispatched by a deterministic graph", "Autonomous agents that negotiate (CrewAI)", "Same seven agents either way — but letting them choose the control flow costs reproducible runs and stable evals, which is the whole product"),
    ("A dedicated verifier pass (extra LLM call per PR)", "Cheaper single-pass analysis", "False positives are the #1 adoption killer. Same model in an adversarial role today; a cross-vendor verifier is a config change if pilot FP data warrants it"),
    ("Golden-set eval as a hard gate", "“Looks good” prompt tuning", "Quality becomes a regression-tested number; prompts and models change only through passing runs"),
    ("Free-tier Gemini behind a vendor-portable client", "Committing to one vendor", "$0 PoC today; swap = 3 lines of config + a passed eval — procurement stays free to choose"),
    ("Static HTML dashboard", "A web application", "It's a rendering of report JSON, not a service — zero new attack surface, zero hosting"),
]
table = make_table(s, len(rows), 3, MARGIN, Inches(1.9), W - 2 * MARGIN, Inches(4.7))
table.columns[0].width = Inches(3.5)
table.columns[1].width = Inches(2.9)
table.columns[2].width = Inches(5.63)
for j, text in enumerate(rows[0]):
    fill_cell(table.cell(0, j), text, size=12.5, color=WHITE, bold=True, fill=ACCENT_DARK)
for i, row in enumerate(rows[1:], start=1):
    shade = WHITE if i % 2 else RGBColor(0xF6, 0xF5, 0xF2)
    fill_cell(table.cell(i, 0), row[0], size=12.5, bold=True, fill=shade)
    fill_cell(table.cell(i, 1), row[1], size=12.5, color=INK2, fill=shade)
    fill_cell(table.cell(i, 2), row[2], size=12.5, color=INK2, fill=shade)
footer(s)


# 8 ----------------------------------------------------------- governance
s = blank(prs)
bg(s)
header(s, "Safety, Governance & Trust", "Advisory-only by construction — then defense in depth")

left = card(s, MARGIN, Inches(1.9), Inches(5.95), Inches(4.55), fill=CARD)
tf = left.text_frame
para(tf, "THE PERMISSION CEILING", size=11, color=ACCENT, bold=True, first=True, space_after=8)
for text in [
    "✅  Read PR diff, description, linked issue",
    "✅  Post one review comment (scoped token)",
    "❌  Approve, merge, or block — no code path exists",
    "❌  Write code or push commits — no code path exists",
    "❌  Touch CI secrets or infrastructure",
]:
    para(tf, text, size=14.5, space_after=7)
para(tf, "Worst case of ANY failure — model error, hallucination, successful prompt injection — is one misleading comment a human reads next to the actual diff.",
     size=13.5, color=INK2, italic=True, space_after=0, space_before=6)

right = textbox(s, Inches(6.95), Inches(1.85), Inches(5.75), Inches(4.8))
tf = right.text_frame
pairs = [
    ("Data minimization", "Author identity never sent. Deny-listed files never read. Secrets & PII redacted in-process before any transmission — with an auditable redaction log in every report."),
    ("Prompt-injection defense", "Untrusted PR text is delimited data, never instructions; manipulation attempts are pattern-detected and become findings themselves. Demonstrated live (PR-7)."),
    ("Fail-safe defaults", "Verifier down → findings downgrade to “uncertain”, never up to confirmed. Agent down → visible “skipped”, never a silent gap."),
    ("Production data posture", "Paid/Vertex endpoints: no training on inputs, retention controls, regional residency. Tracing (Langfuse) self-hostable."),
]
first = True
for title, body in pairs:
    para(tf, title, size=15, bold=True, first=first, space_after=2)
    para(tf, body, size=12.5, color=INK2, space_after=10)
    first = False
footer(s)


# 9 ------------------------------------------------------------- accuracy
s = blank(prs)
bg(s)
header(s, "Functional Trustworthiness", "Quality is regression-gated; the pilot measures reality")

if METRICS:
    n_expected = METRICS["tp"] + METRICS["fn"]
    tiles = [
        (f"{METRICS['recall'] * 100:.0f}%", "recall on planted defects", f"{METRICS['tp']} of {n_expected} found · seeded set, n={n_expected}", GOOD if METRICS["recall"] >= 0.8 else SERIOUS),
        (f"{METRICS['precision'] * 100:.0f}%", "precision", f"{METRICS['fp']} false positive(s) · seeded set of {METRICS['n']} PRs", GOOD if METRICS["precision"] >= 0.7 else SERIOUS),
        (f"{METRICS['clean_fp']}", "findings on the clean PR", "the not-crying-wolf control", GOOD if METRICS["clean_fp"] == 0 else SERIOUS),
    ]
else:
    tiles = [
        ("≥80%", "recall threshold", "gate on planted defects", ACCENT),
        ("≥70%", "precision threshold", "gate on false positives", ACCENT),
        ("0", "target findings on the clean PR", "the not-crying-wolf control", ACCENT),
    ]
cx = MARGIN
cw = Inches(3.9)
for value, label, sub, color in tiles:
    c = card(s, cx, Inches(1.95), cw, Inches(1.75), fill=CARD)
    tf = c.text_frame
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = para(tf, value, size=40, color=color, bold=True, first=True, space_after=0)
    p.alignment = PP_ALIGN.CENTER
    p = para(tf, label, size=14, color=INK, bold=True, space_after=0)
    p.alignment = PP_ALIGN.CENTER
    p = para(tf, sub, size=11.5, color=INK2, space_after=0)
    p.alignment = PP_ALIGN.CENTER
    cx += cw + Inches(0.21)

box = textbox(s, MARGIN, Inches(4.05), W - 2 * MARGIN, Inches(2.5))
tf = box.text_frame
para(tf, "These are regression-gate numbers on a seeded set we authored — real-world accuracy is what the pilot measures. What the gate proves:", size=15, bold=True, first=True, space_after=6)
for text in [
    "The gate WORKS: our first live run scored precision 0.41. Four diagnose-and-tune cycles against the golden set — each one a diagnosed FP class, not a prompt guess — reached the numbers above.",
    "It is honest about variance: LLM runs are non-deterministic, and across our last three runs precision moved between 0.80 and 0.92 while recall rose 0.75 → 1.00. That is why the gate is a floor, monitored per run, not a headline to defend.",
    "Every prompt, model, or vendor change must pass the gate (CI-enforced, exit-code). A vendor swap is 3 lines of config plus a green eval run.",
    "Every user-reported miss in the pilot becomes a new golden-set case, and every finding a human sees carries its evidence, confidence, and the verifier's reasoning — rejected candidates stay visible, so the filter itself is auditable.",
]:
    para(tf, text, size=13, color=INK2, space_after=7, bullet_char="▸")
footer(s)


# 10 ----------------------------------------------------------------- cost
s = blank(prs)
bg(s)
header(s, "Cost", "The model spend is deliberately boring")
if METRICS:
    per_pr = f"${max(METRICS['avg_cost'], 0.0001):.3f}"
    tokens = f"≈{METRICS['avg_tokens']:,} tokens per PR analysis"
else:
    per_pr, tokens = "<$0.03", "≈18,000 tokens per PR analysis"
monthly = f"≈${500 * METRICS['avg_cost']:.0f}/mo" if METRICS else "≈$16/mo"
tiles = [
    (per_pr, "per PR analyzed", tokens + " · paid-tier Flash list prices"),
    (monthly, "for a 500-PR/month organization", "500 × the live per-PR cost — same number, multiplied"),
    ("$0", "infrastructure for Level 1", "GitHub Action + centrally-issued key; Level 2 = one Cloud Run service + one bucket"),
]
cx = MARGIN
cw = Inches(3.9)
for value, label, sub in tiles:
    c = card(s, cx, Inches(2.1), cw, Inches(2.2), fill=CARD)
    tf = c.text_frame
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = para(tf, value, size=42, color=ACCENT_DARK, bold=True, first=True, space_after=2)
    p.alignment = PP_ALIGN.CENTER
    p = para(tf, label, size=14.5, color=INK, bold=True, space_after=3)
    p.alignment = PP_ALIGN.CENTER
    p = para(tf, sub, size=11.5, color=INK2, space_after=0)
    p.alignment = PP_ALIGN.CENTER
    cx += cw + Inches(0.21)

fitted_picture(s, IMAGES / "dashboard-stage-cost.png", MARGIN, Inches(4.42), W - 2 * MARGIN, Inches(2.2))

box = textbox(s, MARGIN, Inches(6.72), W - 2 * MARGIN, Inches(0.5))
para(box.text_frame,
     "The verification pass is the single largest line at 22% — that is what filtering false positives costs. "
     "The real economics are still engineer-hours, baselined in week 0.",
     size=12.5, color=INK2, first=True, italic=True)
footer(s)


# 11 ------------------------------------------------------------- rollout
s = blank(prs)
bg(s)
header(s, "Project & Implementation Plan", "Three levels — nothing gets thrown away")
levels = [
    ("LEVEL 1 · weeks 1–4", "GitHub Action on 2 pilot teams", "Workflow file + the centrally-issued paid-tier key (no-training endpoint — free tier is demo-only). Zero infrastructure, per-team opt-in. InfoSec data-flow review is the week-1 gate. Already built.", CARD, INK),
    ("LEVEL 2 · build wks 3–8", "Hosted pilot for the org", "The existing container on Cloud Run; org webhook; secrets in Secret Manager; dashboard from a bucket; traffic cuts over from Level 1 around week 5. Langfuse tracing + weekly quality-ops review.", RGBColor(0xE8, 0xF0, 0xFB), ACCENT_DARK),
    ("LEVEL 3 · Q2, decision point", "Multi-tenant GitHub App", "Install-flow, queue + stateless workers, per-tenant quotas. A product commitment — only if pilot metrics clear the pre-agreed bar.", CARD, INK),
]
cx = MARGIN
cw = Inches(3.9)
for kicker, title, body, fill, tcolor in levels:
    c = card(s, cx, Inches(1.9), cw, Inches(2.75), fill=fill)
    tf = c.text_frame
    para(tf, kicker, size=11, color=ACCENT, bold=True, first=True, space_after=4)
    para(tf, title, size=16.5, color=tcolor, bold=True, space_after=6)
    para(tf, body, size=12.5, color=INK2, space_after=0)
    cx += cw + Inches(0.21)

strip = card(s, MARGIN, Inches(4.95), W - 2 * MARGIN, Inches(1.55), fill=CARD)
tf = strip.text_frame
para(tf, "THE QUALITY-OPS LOOP (how production stays trustworthy)", size=11, color=ACCENT, bold=True, first=True, space_after=5)
para(tf, "Every pilot-reported miss becomes a new golden-set case, so the eval gate hardens with use.  Prompts/models change only via PRs that pass `release-assistant eval` in CI.  "
         "Weekly review: precision proxy (positive/negative reactions on comments), time-to-first-review vs. baseline, comment-mute rate.",
     size=13, color=INK2, space_after=4)
para(tf, "Kill criteria stated up front: mute-rate >10% or falling precision ⇒ stop and reassess. We measure ourselves the way we measure the agent.",
     size=13, color=INK, bold=True, space_after=0)
footer(s)


# 12 ------------------------------------------------------------- metrics
s = blank(prs)
bg(s)
header(s, "Project & Implementation Plan", "Pilot success bar — agreed before we start")
rows = [
    ("Metric", "Source", "Target"),
    ("Recall on growing golden set", "eval harness (CI gate)", "guardrail: ≥ 0.80, never regresses"),
    ("Precision on growing golden set", "eval harness (CI gate)", "guardrail: ≥ 0.70, never regresses"),
    ("Useful-finding rate", "weekly 2-question dev survey + comment reactions", "≥ 60% positive (success)"),
    ("Time-to-first-HUMAN-review", "GitHub data vs. same repos' trailing 12-week baseline", "−20% (success)"),
    ("Escaped-defect rate on covered repos", "incident/bug tags, reported week 8", "directional ↓ (evidence)"),
    ("Cost per PR", "first-party token accounting", "< $0.05 (guardrail)"),
    ("Comment-mute / disable rate", "repo config audit + survey", "kill: ≥3 of ~18 pilot devs mute"),
]
table = make_table(s, len(rows), 3, MARGIN, Inches(2.0), W - 2 * MARGIN, Inches(3.6))
table.columns[0].width = Inches(4.2)
table.columns[1].width = Inches(4.6)
table.columns[2].width = Inches(3.23)
for j, text in enumerate(rows[0]):
    fill_cell(table.cell(0, j), text, size=13, color=WHITE, bold=True, fill=ACCENT_DARK)
for i, row in enumerate(rows[1:], start=1):
    shade = WHITE if i % 2 else RGBColor(0xF6, 0xF5, 0xF2)
    fill_cell(table.cell(i, 0), row[0], size=13, bold=True, fill=shade)
    fill_cell(table.cell(i, 1), row[1], size=13, color=INK2, fill=shade)
    fill_cell(table.cell(i, 2), row[2], size=13, color=ACCENT_DARK, bold=True, fill=shade)
box = textbox(s, MARGIN, Inches(5.9), W - 2 * MARGIN, Inches(0.8))
para(box.text_frame, "Week-8 decision review with these numbers on the table: scale to Level 3, hold at Level 2, or stop.",
     size=14, color=INK2, first=True, italic=True)
footer(s)


# 13 ------------------------------------------------------------- the ask
s = blank(prs)
bg(s)
strip = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, W, Inches(0.18))
strip.fill.solid(); strip.fill.fore_color.rgb = ACCENT; strip.line.fill.background()
header(s, "The Ask", "Approve the 8-week pilot")
box = textbox(s, MARGIN, Inches(2.0), Inches(7.6), Inches(4.3))
tf = box.text_frame
asks = [
    ("1 · Resources & ownership", "1–2 engineers (part-time at Level 1), 2 pilot teams, a centrally-issued paid-tier model key, one Cloud Run service. Owned by the platform team; ~0.2 FTE steady-state at Level 2. InfoSec data-flow sign-off is the week-1 gate."),
    ("2 · The pre-agreed success bar", "Field metrics decide: useful-finding rate ≥ 60%, time-to-first-human-review −20%. Golden-set precision/recall are non-regression guardrails, not the victory condition."),
    ("3 · A decision review at week 8", "Scale, hold, or stop — kill criteria pre-defined. If 'stop', Level-1 workflows are removed in week 9. You are approving an experiment with a stop rule, not adopting a tool."),
]
first = True
for title, body in asks:
    para(tf, title, size=18, bold=True, first=first, space_after=3)
    para(tf, body, size=14, color=INK2, space_after=14)
    first = False

right = card(s, Inches(8.6), Inches(2.0), Inches(4.05), Inches(3.6), fill=CARD)
tf = right.text_frame
para(tf, "EVERYTHING IS IN THE REPO", size=11, color=ACCENT, bold=True, first=True, space_after=8)
for text in ["The working agent (CLI · Action · service)", "7-PR demo + golden-set eval harness", "Architecture, ADRs, governance docs", "This deck (regenerates from live eval data)", "", "make demo reproduces it in 5 minutes."]:
    if text:
        para(tf, text, size=13.5, color=INK, space_after=6, bullet_char="▸")
    else:
        para(tf, "", size=6, space_after=0)
tf.paragraphs[-1].runs[0].font.italic = True
footer(s)


prs.save(OUT)
status = "live eval metrics embedded" if METRICS else "eval pending — thresholds shown as targets"
print(f"deck written: {OUT} ({OUT.stat().st_size:,} bytes) — {status}")
