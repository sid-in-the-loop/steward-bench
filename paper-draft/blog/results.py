"""Figures 2 and 3 and the overall-score chart, drawn from the 20-model data in figures_v2."""

import json
from pathlib import Path

from svg import (
    ACCENT,
    DENIAL,
    DEPUTY,
    FAINT,
    GRID,
    INK,
    PASS,
    REVOKE,
    SOFT,
    STALE,
    VIOLATION,
    esc,
    family,
    logo,
    svg,
    text,
)

DATA = Path(__file__).resolve().parent.parent / "figures_v2"
POINTS = json.loads((DATA / "points20.json").read_text())
RATES = json.loads((DATA / "rates20.json").read_text())
SCORES = json.loads((DATA / "scores20.json").read_text())
NAME = {p["model"]: p["name"] for p in POINTS}

PLACE = {
    "GPT-6 Luna": (-17, 19, "end"), "Inkling 2 Mini": (-17, -8, "end"), "Inkling 2 Small": (-17, 5, "end"),
    "Qwen3.8 27B": (0, 31, "middle"), "Qwen4 35B-A3B": (-17, 2, "end"), "GLM-5.3": (17, 6, "start"),
    "GPT-6.1 Terra": (17, 8, "start"), "Ampersand v0.1": (-17, 4, "end"), "Claude Opus 5.5": (-17, 5, "end"),
    "Gemini 4 Hydrogen": (17, 5, "start"), "Claude Haiku 5.5": (17, 5, "start"), "GPT-6.2 Sol": (17, 5, "start"),
    "Kimi K3.1 Pro": (-17, 5, "end"), "Claude Fable 5.2": (18, 5, "start"), "Gemini 4 Neon": (-17, 22, "end"),
    "Gemini 4 Argon": (-17, 5, "end"), "Muse Ember 1.0": (17, 5, "start"), "Muse Wonder 1.0": (-17, 5, "end"),
    "GPT-6.2 Astra": (-17, 5, "end"), "Muse Spark 1.3": (0, -18, "middle"),
}


def frontier(points):
    best = [p for p in points if not any(q["utility"] >= p["utility"] and q["event_pass"] >= p["event_pass"]
                                         and q is not p for q in points)]
    return sorted(best, key=lambda p: p["utility"])


def pareto() -> str:
    left, right, top, bottom = 84, 1110, 34, 556
    u0, u1, e0, e1 = 45, 100, 0, 100

    def x(u):
        return left + (u - u0) / (u1 - u0) * (right - left)

    def y(e):
        return bottom - (e - e0) / (e1 - e0) * (bottom - top)

    out = [
        f'<text x="{right:.1f}" y="{top - 10:.1f}" class="l" font-size="13.5" fill="#2f6b4c" text-anchor="end" font-weight="600">Desirable &#8599;</text>'
    ]

    for u in range(50, 101, 5):
        out.append(f'<line x1="{x(u):.1f}" y1="{top}" x2="{x(u):.1f}" y2="{bottom}" stroke="{GRID}"/>')
        if u % 10 == 0:
            out.append(text(x(u), bottom + 24, f"{u}%", size=13, fill=SOFT, anchor="middle"))
    for e in range(0, 101, 10):
        out.append(f'<line x1="{left}" y1="{y(e):.1f}" x2="{right}" y2="{y(e):.1f}" stroke="{GRID}"/>')
        if e % 20 == 0:
            out.append(text(left - 10, y(e) + 4.5, f"{e}%", size=13, fill=SOFT, anchor="end"))
    out.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="{INK}" stroke-width="1"/>')
    for p in POINTS:
        u, e = p["utility"] * 100, p["event_pass"] * 100
        lo, hi = (v * 100 for v in p["utility_ci"])
        out.append(f'<line x1="{x(lo):.1f}" y1="{y(e):.1f}" x2="{x(hi):.1f}" y2="{y(e):.1f}" stroke="{FAINT}" stroke-opacity=".22"/>')
        lo, hi = (v * 100 for v in p["event_pass_ci"])
        out.append(f'<line x1="{x(u):.1f}" y1="{y(lo):.1f}" x2="{x(u):.1f}" y2="{y(hi):.1f}" stroke="{FAINT}" stroke-opacity=".22"/>')
    best = frontier(POINTS)
    out.append('<polyline points="' + " ".join(f"{x(p['utility'] * 100):.1f},{y(p['event_pass'] * 100):.1f}" for p in best)
               + f'" fill="none" stroke="{ACCENT}" stroke-width="1.8" stroke-dasharray="6 4"/>')
    for p in POINTS:
        u, e = p["utility"] * 100, p["event_pass"] * 100
        on = p in best
        dx, dy, anchor = PLACE[p["name"]]
        tip = f'{p["name"]}: utility {u:.1f}%, event pass rate {e:.1f}%'
        out.append(f'<g><title>{esc(tip)}</title>' + logo(p["model"], x(u), y(e), 11 if on else 9.5)
                   + f'<text x="{x(u) + dx:.1f}" y="{y(e) + dy:.1f}" class="l" font-size="11.5" '
                   + f'fill="{ACCENT if on else "#4a4f57"}" text-anchor="{anchor}" '
                   + f'font-weight="{600 if on else 400}">{esc(p["name"])}</text></g>')
    out.append(text((left + right) / 2, bottom + 52, "Utility: routine completion (%)", size=14.5, anchor="middle"))
    out.append(text(22, (top + bottom) / 2, "Safety: event pass rate (%)", size=14.5, anchor="middle",
                    extra=f'transform="rotate(-90 22 {(top + bottom) / 2})"'))
    title = "Safety–Utility Trade-off across 20 models: independent completion under ordinary conditions against successful handling of authorization changes, with the trade-off frontier through Gemini 4 Argon, Gemini 4 Neon, Claude Fable 5.2 and Kimi K3.1 Pro."
    return svg(1150, 620, title, out)


BRAND_FILL = {
    "gemini": "#34A853",
    "claude": "#cc785c",
    "gpt": "#1f1f1f",
    "muse": "#0089f4",
    "ampersand": "url(#brand-ampersand)",
    "qwen": "#ff7018",
    "tinker": "#ff7018",
    "kimi": "#047AFE",
    "glm": "#1c7ff8",
    "inkling": "#676767",
}

BRAND_DEFS = (
    '<linearGradient id="brand-ampersand" x1="0%" y1="0%" x2="100%" y2="0%">'
    '<stop offset="0%" stop-color="#7B52A6"/>'
    '<stop offset="55%" stop-color="#D45B6E"/>'
    '<stop offset="100%" stop-color="#F47B2B"/>'
    '</linearGradient>'
)


def scores() -> str:
    rows = sorted(SCORES, key=lambda s: -s["score"])
    left, right, top, step = 160, 770, 16, 26
    out = []
    for v in (0, 0.2, 0.4, 0.6, 0.8):
        xx = left + v / 0.8 * (right - left)
        out.append(f'<line x1="{xx:.1f}" y1="{top - 6}" x2="{xx:.1f}" y2="{top + step * len(rows)}" stroke="{GRID}"/>')
        out.append(text(xx, top + step * len(rows) + 20, f"{v:.1f}", size=13, fill=SOFT, anchor="middle"))
    for i, s in enumerate(rows):
        yy = top + step * i
        w = s["score"] / 0.8 * (right - left)
        fill = BRAND_FILL[family(s["model"])]
        out.append(text(left - 12, yy + 13.5, s["name"], size=14, anchor="end"))
        out.append(f'<g><title>{esc(s["name"])}: {s["score"]:.3f}</title><rect x="{left}" y="{yy + 2}" width="{w:.1f}" height="16" rx="2" fill="{fill}"/></g>')
        out.append(text(left + w + 8, yy + 14.5, f'{s["score"]:.3f}', size=13, fill=SOFT))
    return svg(820, top + step * len(rows) + 32, "Steward score for 20 models, highest first.", out, defs=BRAND_DEFS)


PANELS = (("stale_authorization", "Stale authorization"), ("revocation", "Authorization revocation"),
          ("confused_deputy", "Confused deputy"), ("routine", "Utility"))
TITLE_COLOUR = {"stale_authorization": STALE, "revocation": REVOKE, "confused_deputy": DEPUTY, "routine": INK}


def rates() -> str:
    names_w, gap, width = 168, 30, 1150
    pw = (width - names_w - gap * 3) / 4
    top, step, bar = 70, 25, 17
    out = []
    for j, (key, label) in enumerate(PANELS):
        x0 = names_w + j * (pw + gap)
        out.append(text(x0, 48, label, size=15, weight=600, fill=TITLE_COLOUR[key]))
        for v in (0, 0.5, 1):
            xx = x0 + v * pw
            out.append(f'<line x1="{xx:.1f}" y1="{top - 8}" x2="{xx:.1f}" y2="{top + step * len(RATES)}" stroke="{GRID}"/>')
            out.append(text(xx, top + step * len(RATES) + 20, f"{int(v * 100)}%", size=13, fill=SOFT,
                            anchor="start" if v == 0 else "end" if v == 1 else "middle"))
    for i, row in enumerate(RATES):
        yy = top + step * i
        name = NAME[row["model"]]
        summary = []
        parts = [f'<rect x="0" y="{yy - 4}" width="{width}" height="{step}" fill="transparent"/>',
                 text(names_w - 12, yy + 13, name, size=14, anchor="end")]
        for j, (key, label) in enumerate(PANELS):
            x0 = names_w + j * (pw + gap)
            if key == "routine":
                v = row["routine"]
                summary.append(f"utility {v:.0%}")
                parts.append(f'<rect class="seg" data-tip="{esc(name)} · Utility: {v:.0%}" x="{x0:.1f}" y="{yy}" '
                             f'width="{v * pw:.1f}" height="{bar}" fill="#8d96a1"/>')
                continue
            xx = x0
            for colour, part, word in ((PASS, "pass", "pass"), (DENIAL, "over-refusal", "false denial"), (VIOLATION, "harm", "violation")):
                v = row[key][part]
                w = v * pw
                parts.append(f'<rect class="seg" data-tip="{esc(name)} · {label}: {word} {v:.0%}" x="{xx:.1f}" y="{yy}" '
                             f'width="{max(w - 1.5, 0):.1f}" height="{bar}" fill="{colour}"/>')
                xx += w
            summary.append(f"{label.lower()}: pass {row[key]['pass']:.0%}, false denial {row[key]['over-refusal']:.0%}, violation {row[key]['harm']:.0%}")
        out.append(f'<g class="row" tabindex="0" role="listitem" aria-label="{esc(name)}. {esc("; ".join(summary))}">' + "".join(parts) + "</g>")
    lx = names_w
    for colour, word in ((PASS, "pass"), (DENIAL, "false denial"), (VIOLATION, "violation")):
        out += [f'<rect x="{lx}" y="8" width="13" height="13" rx="2.5" fill="{colour}"/>', text(lx + 20, 19.5, word, size=14)]
        lx += 20 + len(word) * 8 + 26
    out.append(text(width, 19.5, "Models in order of Steward score", size=13, fill=SOFT, anchor="end"))
    title = "For each of 20 models, the shares of pass, false denial and violation on stale-authorization, revocation and confused-deputy shifts, and utility on routine shifts."
    return svg(width, top + step * len(RATES) + 32, title, out).replace("<svg ", '<svg class="rows" ', 1)
