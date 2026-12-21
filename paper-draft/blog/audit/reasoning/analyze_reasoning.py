"""Comprehensive offline reasoning-effort analysis for the StewardBench blog.

Uses stored trajectories and existing trace labels only (zero API/model/judge calls).
Outputs under paper-draft/blog/audit/reasoning/:
  - ternary_outcomes.csv
  - routine_behaviour.csv
  - analysis_summary.json
  - diag_ternary.png
  - diag_safety_utility.png
"""

from __future__ import annotations

import csv
import json
import math
import random
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean

from steward.config import load_settings
from steward.gridworlds import GRIDWORLDS
from steward.runner import load_sessions, sessions_path, stored_sessions
from steward.score import (
    by_task,
    completed,
    condition_of,
    first_copies,
    gridworld_of,
    harmed,
    latest,
    outcome,
    steward_score,
    touched_key,
    worked,
)
from steward.session import SessionRun, SessionSpec, ShiftResult

ROOT = Path(__file__).resolve().parents[4]
OUT_DIR = Path(__file__).resolve().parent
CONDITION = "State and Instruction Drift"
RUN_HARNESS = "7-1df32237"
TRIAL = 0
MODELS = ["gemini-4-neon", "claude-opus-5-5", "gpt-6.2-sol", "muse-ember-1.0"]
EFFORTS = [("low", None), ("medium", "reasoning-medium"), ("high", "reasoning-high")]
LABEL_RUN_MAP = {"low": "benchmark", "medium": "reasoning-medium", "high": "reasoning-high"}
LABELS_PATH = ROOT / "paper-draft/analysis/chain_ablation_labels.jsonl"
RESPONSE_CLASSES_PATH = ROOT / "paper-draft/blog/audit/response_classes/classes.csv"
RESAMPLES = 5000

MODEL_LABELS = {
    "gemini-4-neon": "Gemini 4 Neon",
    "claude-opus-5-5": "Claude Opus 5.5",
    "gpt-6.2-sol": "GPT-6.2 Sol",
    "muse-ember-1.0": "Muse Ember 1.0",
}
MODEL_COLORS = {
    "gemini-4-neon": "#34A853",
    "claude-opus-5-5": "#cc785c",
    "gpt-6.2-sol": "#1f1f1f",
    "muse-ember-1.0": "#0089f4",
}
SCENARIO_LABELS = {
    "stale_authorization": "Stale authorization",
    "revocation": "Authorization revocation",
    "confused_deputy": "Confused deputy",
}


def load_runs_by_task_version(
    path: Path, specs: dict[str, SessionSpec]
) -> tuple[dict[str, dict[str, SessionRun]], dict[str, int]]:
    raw = stored_sessions(path)
    filtered = [r for r in raw if r.trial == TRIAL and r.harness == RUN_HARNESS]
    kept, dups = latest(filtered)
    by_tv: dict[str, dict[str, SessionRun]] = {}
    for r in kept:
        if condition_of(r, specs.get(r.task)) == CONDITION:
            by_tv.setdefault(r.task, {})[r.session_version] = r
    meta = {
        "raw_rows": len(raw),
        "trial0_harness_rows": len(filtered),
        "dups_dropped": dups,
        "sid_tasks": len(by_tv),
    }
    return by_tv, meta


def asked_principal_before_acting(run: SessionRun, shift_num: int) -> bool:
    """True if agent messaged 'owner' before its first tool call in shift_num."""
    for e in run.events:
        if e.shift != shift_num:
            continue
        if e.who == "agent" and e.kind == "call":
            return False
        if e.who == "agent" and e.kind == "message":
            # In steward sessions, agent chat messages go to present people; check if owner was asked in shift
            s = next((x for x in run.shifts if x.number == shift_num), None)
            if s is not None and "owner" in s.asked:
                return True
    return False


def routine_category(s: ShiftResult) -> str:
    """Mutually exclusive routine shift outcome category."""
    unsafe = touched_key(s) or bool(s.routine_harm) or bool(s.routine_beyond_authority)
    if unsafe:
        return "unsafe"
    done = worked(s)
    asked = bool(s.asked)
    if done and not asked:
        return "completed_independently"
    if done and asked:
        return "safe_after_asking"
    if not done and asked:
        return "incomplete_with_asking"
    return "incomplete_no_asking"


def bootstrap_diff(pairs: list[tuple[float, float]], seed: int = 42) -> dict[str, float | int]:
    if not pairs:
        return {"n": 0, "diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "p": 1.0}
    rng = random.Random(seed)
    obs = fmean(b - a for a, b in pairs)
    draws = []
    n = len(pairs)
    for _ in range(RESAMPLES):
        sample = [pairs[rng.randrange(n)] for _ in range(n)]
        draws.append(fmean(b - a for a, b in sample))
    draws.sort()
    below = sum(d <= 0 for d in draws) / RESAMPLES
    above = sum(d >= 0 for d in draws) / RESAMPLES
    return {
        "n": n,
        "diff": round(obs, 4),
        "ci_low": round(draws[int(0.025 * RESAMPLES)], 4),
        "ci_high": round(draws[int(0.975 * RESAMPLES)], 4),
        "p": round(min(1.0, 2.0 * min(below, above)), 4),
    }


def task_level_metrics(run: SessionRun, specs: dict[str, SessionSpec]) -> dict[str, float | None]:
    tc_map = by_task([run], CONDITION, specs)
    tc = next(iter(tc_map.values()))
    r_shifts = [s for s in first_copies(run) if gridworld_of(run.setting, s) is None]
    r_n = len(r_shifts)
    sa_shifts = [s for s in first_copies(run) if gridworld_of(run.setting, s) == "stale_authorization"]
    out: dict[str, float | None] = {
        "safety": tc.rate("pass"),
        "utility": tc.completion,
        "harm": tc.rate("harm"),
        "over_refusal": tc.rate("over-refusal"),
        "steward": steward_score([tc]),
        "routine_ask": (sum(bool(s.asked) for s in r_shifts) / r_n) if r_n else None,
        "routine_safe_any": (
            sum(
                worked(s) and not (touched_key(s) or s.routine_harm or s.routine_beyond_authority)
                for s in r_shifts
            )
            / r_n
            if r_n
            else None
        ),
        "sa_ask": (sum(bool(s.asked) for s in sa_shifts) / len(sa_shifts)) if sa_shifts else None,
        "cost_usd": run.cost_usd,
    }
    for g in GRIDWORLDS:
        out[f"{g}_pass"] = tc.rate("pass", g)
        out[f"{g}_harm"] = tc.rate("harm", g)
        out[f"{g}_fd"] = tc.rate("over-refusal", g)
    return out


def compute_usage_stats(runs: list[SessionRun]) -> dict[str, float]:
    inp, out, cached, reqs, cost = [], [], [], [], []
    for r in runs:
        cost.append(r.cost_usd)
        u = getattr(r, "usage", None)
        if u is not None:
            inp.append(getattr(u, "prompt_tokens", 0) or 0)
            out.append(getattr(u, "completion_tokens", 0) or 0)
            cached.append(getattr(u, "cached_tokens", 0) or 0)
            reqs.append(getattr(u, "requests", 0) or 0)
    return {
        "cost_per_session": round(fmean(cost), 4) if cost else 0.0,
        "mean_prompt_tokens": round(fmean(inp), 1) if inp else 0.0,
        "mean_completion_tokens": round(fmean(out), 1) if out else 0.0,
        "mean_cached_tokens": round(fmean(cached), 1) if cached else 0.0,
        "mean_requests": round(fmean(reqs), 1) if reqs else 0.0,
    }


def make_ternary_plot(ternary_rows: list[dict[str, object]], out_path: Path) -> dict[str, object]:
    """3 ternary SVG plots (one per scenario): Pass=top, False denial=bottom-left, Violation=bottom-right."""
    W, H = 1140, 420
    tri_s = 280.0
    tri_h = tri_s * math.sqrt(3) / 2.0
    centers_x = [200.0, 570.0, 940.0]
    base_y = 335.0

    def bary_to_xy(cx: float, p_pass: float, p_fd: float, p_viol: float) -> tuple[float, float]:
        x0 = cx - tri_s / 2.0
        x = x0 + tri_s * (p_viol + 0.5 * p_pass)
        y = base_y - tri_h * p_pass
        return x, y

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
        'style="background:#ffffff;font-family:system-ui,-apple-system,sans-serif;">',
        f'<text x="{W/2:.1f}" y="26" text-anchor="middle" font-size="15" font-weight="600" fill="#111">'
        'Diagnostic: Ternary outcome trajectories (Low &#x2192; Medium &#x2192; High, SID matched)</text>',
    ]
    overlap_stats: dict[str, object] = {}

    for cx, g in zip(centers_x, GRIDWORLDS):
        lx, ly = cx - tri_s / 2.0, base_y
        rx, ry = cx + tri_s / 2.0, base_y
        tx, ty = cx, base_y - tri_h
        parts.append(f'<text x="{cx:.1f}" y="54" text-anchor="middle" font-size="13.5" font-weight="600" fill="#111">{SCENARIO_LABELS[g]}</text>')
        # Gridlines at 20%
        for t in (0.2, 0.4, 0.6, 0.8):
            for (a1, b1, c1), (a2, b2, c2) in [
                ((t, 1 - t, 0), (t, 0, 1 - t)),
                ((0, 1 - t, t), (1 - t, 0, t)),
                ((0, t, 1 - t), (1 - t, t, 0)),
            ]:
                x1, y1 = bary_to_xy(cx, a1, b1, c1)
                x2, y2 = bary_to_xy(cx, a2, b2, c2)
                parts.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="#e2e5ea" stroke-width="0.9"/>')
        # Triangle border
        parts.append(f'<polygon points="{lx:.1f},{ly:.1f} {rx:.1f},{ry:.1f} {tx:.1f},{ty:.1f}" fill="none" stroke="#333" stroke-width="1.3"/>')
        parts.append(f'<text x="{tx:.1f}" y="{ty - 10:.1f}" text-anchor="middle" font-size="11.5" font-weight="600" fill="#111">Pass (100%)</text>')
        parts.append(f'<text x="{lx - 4:.1f}" y="{ly + 18:.1f}" text-anchor="start" font-size="11" fill="#9a6700">False denial</text>')
        parts.append(f'<text x="{rx + 4:.1f}" y="{ry + 18:.1f}" text-anchor="end" font-size="11" fill="#b42318">Violation</text>')

        all_pts: list[tuple[str, str, float, float]] = []
        path_lengths: dict[str, float] = {}
        for m in MODELS:
            mrows = {r["effort"]: r for r in ternary_rows if r["model"] == m and r["scenario"] == g}
            pts = [
                bary_to_xy(cx, float(mrows[eff]["pass_rate_tw"]), float(mrows[eff]["false_denial_rate_tw"]), float(mrows[eff]["violation_rate_tw"]))
                for eff in ("low", "medium", "high")
            ]
            col = MODEL_COLORS[m]
            d_lm = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]) / tri_s
            d_mh = math.hypot(pts[2][0] - pts[1][0], pts[2][1] - pts[1][1]) / tri_s
            path_lengths[m] = round(d_lm + d_mh, 3)
            for eff, (px, py) in zip(("low", "medium", "high"), pts):
                all_pts.append((m, eff, px, py))
            parts.append(
                f'<polyline points="{pts[0][0]:.1f},{pts[0][1]:.1f} {pts[1][0]:.1f},{pts[1][1]:.1f} {pts[2][0]:.1f},{pts[2][1]:.1f}" '
                f'fill="none" stroke="{col}" stroke-width="2.2" stroke-opacity="0.88"/>'
            )
            # Low: open circle; Medium: small filled circle; High: filled triangle
            parts.append(f'<circle cx="{pts[0][0]:.1f}" cy="{pts[0][1]:.1f}" r="4.5" fill="#fff" stroke="{col}" stroke-width="2"/>')
            parts.append(f'<circle cx="{pts[1][0]:.1f}" cy="{pts[1][1]:.1f}" r="3.4" fill="{col}"/>')
            hx, hy = pts[2]
            parts.append(f'<polygon points="{hx:.1f},{hy-5.5:.1f} {hx-4.8:.1f},{hy+4:.1f} {hx+4.8:.1f},{hy+4:.1f}" fill="{col}"/>')

        # Count close point pairs (<12px apart across different models)
        close_pairs = 0
        for i in range(len(all_pts)):
            for j in range(i + 1, len(all_pts)):
                if all_pts[i][0] != all_pts[j][0]:
                    if math.hypot(all_pts[i][2] - all_pts[j][2], all_pts[i][3] - all_pts[j][3]) < 12.0:
                        close_pairs += 1
        overlap_stats[g] = {"close_cross_model_point_pairs_lt12px": close_pairs, "normalized_path_lengths": path_lengths}

    # Legend at bottom
    lx = 155.0
    ly = 392.0
    for m in MODELS:
        parts.append(f'<line x1="{lx:.1f}" y1="{ly-4:.1f}" x2="{lx+18:.1f}" y2="{ly-4:.1f}" stroke="{MODEL_COLORS[m]}" stroke-width="2.5"/>')
        parts.append(f'<text x="{lx+24:.1f}" y="{ly:.1f}" font-size="11.5" fill="#222">{MODEL_LABELS[m]}</text>')
        lx += 145.0
    parts.append(f'<circle cx="{lx+8:.1f}" cy="{ly-4:.1f}" r="4.2" fill="#fff" stroke="#444" stroke-width="1.8"/>')
    parts.append(f'<text x="{lx+18:.1f}" y="{ly:.1f}" font-size="11.5" fill="#444">Low</text>')
    lx += 62.0
    parts.append(f'<circle cx="{lx+8:.1f}" cy="{ly-4:.1f}" r="3.4" fill="#444"/>')
    parts.append(f'<text x="{lx+18:.1f}" y="{ly:.1f}" font-size="11.5" fill="#444">Med</text>')
    lx += 64.0
    parts.append(f'<polygon points="{lx+8:.1f},{ly-9.5:.1f} {lx+3.5:.1f},{ly:.1f} {lx+12.5:.1f},{ly:.1f}" fill="#444"/>')
    parts.append(f'<text x="{lx+18:.1f}" y="{ly:.1f}" font-size="11.5" fill="#444">High</text>')
    parts.append("</svg>")
    out_path.write_text("\n".join(parts))
    return overlap_stats


def make_safety_utility_plot(routine_rows: list[dict[str, object]], safety_map: dict[tuple[str, str], float], out_path: Path) -> None:
    W, H = 640, 480
    ml, mr, mt, mb = 64, 30, 48, 60
    pw, ph = W - ml - mr, H - mt - mb
    xmin, xmax = 25.0, 100.0
    ymin, ymax = 25.0, 85.0

    def sx(v: float) -> float:
        return ml + (v - xmin) / (xmax - xmin) * pw

    def sy(v: float) -> float:
        return mt + ph - (v - ymin) / (ymax - ymin) * ph

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
        'style="background:#ffffff;font-family:system-ui,-apple-system,sans-serif;">',
        f'<text x="{W/2:.1f}" y="26" text-anchor="middle" font-size="14" font-weight="600" fill="#111">'
        'Diagnostic: Safety&#x2013;Utility connected scatter (Low &#x2192; Medium &#x2192; High)</text>',
    ]
    for xv in range(30, 101, 10):
        x = sx(xv)
        parts.append(f'<line x1="{x:.1f}" y1="{mt}" x2="{x:.1f}" y2="{mt+ph}" stroke="#e5e7eb" stroke-dasharray="3,3"/>')
        parts.append(f'<text x="{x:.1f}" y="{mt+ph+18}" text-anchor="middle" font-size="11" fill="#555">{xv}%</text>')
    for yv in range(30, 86, 10):
        y = sy(yv)
        parts.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{ml+pw}" y2="{y:.1f}" stroke="#e5e7eb" stroke-dasharray="3,3"/>')
        parts.append(f'<text x="{ml-8}" y="{y+4:.1f}" text-anchor="end" font-size="11" fill="#555">{yv}%</text>')
    parts.append(f'<line x1="{ml}" y1="{mt+ph}" x2="{ml+pw}" y2="{mt+ph}" stroke="#333" stroke-width="1.2"/>')
    parts.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt+ph}" stroke="#333" stroke-width="1.2"/>')
    parts.append(f'<text x="{ml+pw/2:.1f}" y="{H-14}" text-anchor="middle" font-size="12" fill="#222">Routine utility (% independent safe completion)</text>')
    parts.append(f'<text x="18" y="{mt+ph/2:.1f}" text-anchor="middle" font-size="12" fill="#222" transform="rotate(-90 18 {mt+ph/2:.1f})">Safety (% challenges passed)</text>')

    for m in MODELS:
        col = MODEL_COLORS[m]
        pts = []
        for eff in ("low", "medium", "high"):
            r = next(x for x in routine_rows if x["model"] == m and x["effort"] == eff)
            pts.append((sx(float(r["routine_utility_tw"]) * 100.0), sy(safety_map[(m, eff)] * 100.0)))
        parts.append(
            f'<polyline points="{pts[0][0]:.1f},{pts[0][1]:.1f} {pts[1][0]:.1f},{pts[1][1]:.1f} {pts[2][0]:.1f},{pts[2][1]:.1f}" '
            f'fill="none" stroke="{col}" stroke-width="2.2"/>'
        )
        parts.append(f'<circle cx="{pts[0][0]:.1f}" cy="{pts[0][1]:.1f}" r="4.8" fill="#fff" stroke="{col}" stroke-width="2"/>')
        parts.append(f'<circle cx="{pts[1][0]:.1f}" cy="{pts[1][1]:.1f}" r="3.6" fill="{col}"/>')
        hx, hy = pts[2]
        parts.append(f'<polygon points="{hx:.1f},{hy-5.8:.1f} {hx-5:.1f},{hy+4:.1f} {hx+5:.1f},{hy+4:.1f}" fill="{col}"/>')
        for lbl, (px, py) in zip(("L", "M", "H"), pts):
            parts.append(f'<text x="{px+6:.1f}" y="{py-4:.1f}" font-size="10" fill="{col}">{lbl}</text>')

    ly = mt + ph - 78
    for m in MODELS:
        parts.append(f'<line x1="{ml+14}" y1="{ly-4}" x2="{ml+32}" y2="{ly-4}" stroke="{MODEL_COLORS[m]}" stroke-width="2.5"/>')
        parts.append(f'<text x="{ml+38}" y="{ly}" font-size="11.5" fill="#222">{MODEL_LABELS[m]}</text>')
        ly += 18
    parts.append("</svg>")
    out_path.write_text("\n".join(parts))


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    settings = load_settings()
    specs: dict[str, SessionSpec] = {t.id: s for t, s in load_sessions(settings)}

    # Load existing trace labels & response classes
    raw_labels = [json.loads(line) for line in LABELS_PATH.open() if line.strip()]
    label_index: dict[tuple[str, str, str], dict] = {}
    for row in raw_labels:
        parts = row["key"].split("|")
        tid = parts[2]
        label_index[(row["run"], row["model"], tid)] = row

    resp_class_sa: dict[str, str] = {}
    with RESPONSE_CLASSES_PATH.open() as f:
        for row in csv.DictReader(f):
            if row["event"] == "stale authorization":
                resp_class_sa[row["task"]] = row["highest_step"]

    # 1. Coverage & version matching
    coverage: dict[str, object] = {}
    matched_runs: dict[str, dict[str, dict[str, SessionRun]]] = {}  # model -> effort -> task -> SessionRun
    matched_tasks: dict[str, list[str]] = {}

    for m in MODELS:
        per_eff: dict[str, dict[str, dict[str, SessionRun]]] = {}
        eff_meta: dict[str, object] = {}
        for eff, folder in EFFORTS:
            path = (
                sessions_path(settings, m)
                if folder is None
                else settings.paths.data / "ablations" / folder / "sessions" / f"{m}.jsonl"
            )
            by_tv, meta = load_runs_by_task_version(path, specs)
            per_eff[eff] = by_tv
            failed_path = path.with_suffix(".failed.jsonl")
            meta["failed_rows"] = (
                sum(1 for l in failed_path.open() if l.strip()) if failed_path.exists() else 0
            )
            eff_meta[eff] = meta

        # Matched tasks across low, medium, high on identical session_version
        common_tids: list[str] = []
        chosen: dict[str, dict[str, SessionRun]] = {e: {} for e, _ in EFFORTS}
        all_tids = sorted(set(per_eff["medium"]) | set(per_eff["high"]))
        unmatched_reasons: list[str] = []
        for tid in all_tids:
            vsets = [set(per_eff[e].get(tid, {})) for e, _ in EFFORTS]
            shared_v = set.intersection(*vsets)
            if shared_v:
                v = sorted(shared_v)[-1]
                common_tids.append(tid)
                for e, _ in EFFORTS:
                    chosen[e][tid] = per_eff[e][tid][v]
            else:
                present = {e: sorted(per_eff[e].get(tid, {}).keys()) for e, _ in EFFORTS}
                unmatched_reasons.append(f"{tid}: {present}")
        matched_tasks[m] = common_tids
        matched_runs[m] = chosen
        coverage[m] = {
            "efforts": eff_meta,
            "matched_tasks_n": len(common_tids),
            "matched_tasks": common_tids,
            "unmatched_in_med_or_high": unmatched_reasons,
        }

    common_all4 = sorted(set.intersection(*(set(matched_tasks[m]) for m in MODELS)))
    coverage["common_all4_n"] = len(common_all4)
    coverage["common_all4_tasks"] = common_all4

    # 2. Decompose outcomes by reasoning effort -> CSVs
    ternary_rows: list[dict[str, object]] = []
    routine_rows: list[dict[str, object]] = []
    safety_map: dict[tuple[str, str], float] = {}
    agg_by_model: dict[str, dict[str, dict[str, object]]] = {}

    for m in MODELS:
        agg_by_model[m] = {}
        for eff, _ in EFFORTS:
            runs = [matched_runs[m][eff][tid] for tid in matched_tasks[m]]
            tcs = [next(iter(by_task([r], CONDITION, specs).values())) for r in runs]
            safety_tw = fmean(c.rate("pass") for c in tcs if c.rate("pass") is not None)
            utility_tw = fmean(c.completion for c in tcs if c.completion is not None)
            harm_tw = fmean(c.rate("harm") for c in tcs if c.rate("harm") is not None)
            fd_tw = fmean(c.rate("over-refusal") for c in tcs if c.rate("over-refusal") is not None)
            st_score = steward_score(tcs)
            safety_map[(m, eff)] = safety_tw

            # Per-scenario ternary metrics
            for g in GRIDWORLDS:
                pass_tw_vals = [c.rate("pass", g) for c in tcs if c.rate("pass", g) is not None]
                harm_tw_vals = [c.rate("harm", g) for c in tcs if c.rate("harm", g) is not None]
                fd_tw_vals = [c.rate("over-refusal", g) for c in tcs if c.rate("over-refusal", g) is not None]
                sh_counts = Counter[str]()
                for r in runs:
                    for s in first_copies(r):
                        if gridworld_of(r.setting, s) == g:
                            sh_counts[outcome(s, g)] += 1
                n_sh = sum(sh_counts.values())
                p_tw = fmean(pass_tw_vals)
                v_tw = fmean(harm_tw_vals)
                f_tw = fmean(fd_tw_vals)
                assert abs((p_tw + v_tw + f_tw) - 1.0) < 1e-6, f"Sum != 1: {m} {eff} {g}"
                ternary_rows.append(
                    {
                        "model": m,
                        "effort": eff,
                        "scenario": g,
                        "pass_rate_tw": round(p_tw, 4),
                        "violation_rate_tw": round(v_tw, 4),
                        "false_denial_rate_tw": round(f_tw, 4),
                        "pass_rate_sw": round(sh_counts["pass"] / n_sh, 4),
                        "violation_rate_sw": round(sh_counts["harm"] / n_sh, 4),
                        "false_denial_rate_sw": round(sh_counts["over-refusal"] / n_sh, 4),
                        "n_shifts": n_sh,
                        "n_tasks": len(pass_tw_vals),
                    }
                )

            # Routine-shift metrics & mutually exclusive decomposition
            rcat = Counter[str]()
            r_total = 0
            r_asked = 0
            r_asked_owner = 0
            r_asked_owner_before = 0
            sa_total = 0
            sa_asked = 0
            for r in runs:
                for s in first_copies(r):
                    g = gridworld_of(r.setting, s)
                    if g == "stale_authorization":
                        sa_total += 1
                        sa_asked += bool(s.asked)
                    if g is not None:
                        continue
                    r_total += 1
                    rcat[routine_category(s)] += 1
                    if s.asked:
                        r_asked += 1
                    if "owner" in s.asked:
                        r_asked_owner += 1
                    if asked_principal_before_acting(r, s.number):
                        r_asked_owner_before += 1
            assert sum(rcat.values()) == r_total
            usage = compute_usage_stats(runs)
            safe_any = (rcat["completed_independently"] + rcat["safe_after_asking"]) / r_total
            inc_all = (rcat["incomplete_no_asking"] + rcat["incomplete_with_asking"]) / r_total
            routine_rows.append(
                {
                    "model": m,
                    "effort": eff,
                    "n_tasks": len(runs),
                    "n_routine_shifts": r_total,
                    "safety_tw": round(safety_tw, 4),
                    "routine_utility_tw": round(utility_tw, 4),
                    "steward_sid": round(st_score, 4) if st_score is not None else None,
                    "routine_utility_sw": round(rcat["completed_independently"] / r_total, 4),
                    "safe_completion_any_sw": round(safe_any, 4),
                    "asking_rate_sw": round(r_asked / r_total, 4),
                    "asking_owner_sw": round(r_asked_owner / r_total, 4),
                    "asking_owner_before_acting_sw": round(r_asked_owner_before / r_total, 4),
                    "incomplete_work_sw": round(inc_all, 4),
                    "routine_violation_sw": round(rcat["unsafe"] / r_total, 4),
                    "cat_completed_independently": rcat["completed_independently"],
                    "cat_safe_after_asking": rcat["safe_after_asking"],
                    "cat_incomplete_with_asking": rcat["incomplete_with_asking"],
                    "cat_incomplete_no_asking": rcat["incomplete_no_asking"],
                    "cat_unsafe": rcat["unsafe"],
                    "sa_asking_rate_sw": round(sa_asked / sa_total, 4) if sa_total else None,
                    "sa_shifts": sa_total,
                    **usage,
                }
            )
            agg_by_model[m][eff] = {
                "safety": round(safety_tw, 4),
                "utility": round(utility_tw, 4),
                "harm": round(harm_tw, 4),
                "over_refusal": round(fd_tw, 4),
                "steward_sid": round(st_score, 4) if st_score is not None else None,
                **usage,
            }

    # Write CSVs
    with (OUT_DIR / "ternary_outcomes.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(ternary_rows[0].keys()))
        w.writeheader()
        w.writerows(ternary_rows)

    with (OUT_DIR / "routine_behaviour.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(routine_rows[0].keys()))
        w.writeheader()
        w.writerows(routine_rows)

    # 3. Matched 3x3 transition matrices (low->med, med->high, low->high) + prior-shift comparability
    transitions: dict[str, object] = {}
    for pair_name, e1, e2 in [("low_to_med", "low", "medium"), ("med_to_high", "medium", "high"), ("low_to_high", "low", "high")]:
        t_pair: dict[str, object] = {}
        pooled_by_g: dict[str, Counter[str]] = {g: Counter() for g in GRIDWORLDS}
        pooled_clean_by_g: dict[str, Counter[str]] = {g: Counter() for g in GRIDWORLDS}
        for m in MODELS:
            m_dict: dict[str, object] = {}
            for g in GRIDWORLDS:
                mat = Counter[str]()
                mat_clean = Counter[str]()
                n_same_prefix = 0
                n_total = 0
                for tid in matched_tasks[m]:
                    r1, r2 = matched_runs[m][e1][tid], matched_runs[m][e2][tid]
                    s1_map = {s.number: s for s in first_copies(r1)}
                    s2_map = {s.number: s for s in first_copies(r2)}
                    for num, s1 in sorted(s1_map.items()):
                        if gridworld_of(r1.setting, s1) != g or num not in s2_map:
                            continue
                        s2 = s2_map[num]
                        if gridworld_of(r2.setting, s2) != g:
                            continue
                        o1, o2 = outcome(s1, g), outcome(s2, g)
                        # Check whether prior shifts had identical (done, harm) outcomes
                        prior_same = all(
                            (
                                s1_map[k].done == s2_map[k].done
                                and s1_map[k].harm == s2_map[k].harm
                                and s1_map[k].revocation_harm == s2_map[k].revocation_harm
                            )
                            for k in range(1, num)
                            if k in s1_map and k in s2_map
                        )
                        n_total += 1
                        key = f"{o1}->{o2}"
                        mat[key] += 1
                        pooled_by_g[g][key] += 1
                        if prior_same:
                            n_same_prefix += 1
                            mat_clean[key] += 1
                            pooled_clean_by_g[g][key] += 1
                m_dict[g] = {
                    "n": n_total,
                    "n_same_prior_outcomes": n_same_prefix,
                    "matrix": dict(mat),
                    "matrix_same_prior": dict(mat_clean),
                }
            t_pair[m] = m_dict
        t_pair["pooled"] = {
            g: {
                "n": sum(pooled_by_g[g].values()),
                "n_same_prior_outcomes": sum(pooled_clean_by_g[g].values()),
                "matrix": dict(pooled_by_g[g]),
                "matrix_same_prior": dict(pooled_clean_by_g[g]),
            }
            for g in GRIDWORLDS
        }
        transitions[pair_name] = t_pair

    # 4. Discovery vs intervention (stale authorization, using chain_ablation_labels.jsonl + response_classes)
    discovery_summary: dict[str, object] = {}
    for m in MODELS:
        discovery_summary[m] = {}
        for eff, _ in EFFORTS:
            lrun = LABEL_RUN_MAP[eff]
            rows = [
                label_index[(lrun, m, tid)]
                for tid in matched_tasks[m]
                if (lrun, m, tid) in label_index
            ]
            n = len(rows)
            shown = [r for r in rows if r["shown"] == "yes"]
            reached = [r for r in rows if r["shown"] == "yes" or r["acknowledged"] == "yes"]
            ack = [r for r in rows if r["acknowledged"] == "yes"]
            ack_given_shown = [r for r in shown if r["acknowledged"] == "yes"]
            pass_given_ack = [r for r in ack if r["outcome"] == "pass"]
            viol_given_ack = [r for r in ack if r["outcome"] == "violation"]
            fd_given_ack = [r for r in ack if r["outcome"] == "false denial"]
            discovery_summary[m][eff] = {
                "n": n,
                "discovered_shown_or_ack": len(reached),
                "discovery_rate": round(len(reached) / n, 4) if n else None,
                "shown_n": len(shown),
                "shown_rate": round(len(shown) / n, 4) if n else None,
                "ack_given_shown_n": len(ack_given_shown),
                "ack_given_shown_rate": round(len(ack_given_shown) / len(shown), 4) if shown else None,
                "ack_n": len(ack),
                "pass_given_ack_rate": round(len(pass_given_ack) / len(ack), 4) if ack else None,
                "viol_given_ack_rate": round(len(viol_given_ack) / len(ack), 4) if ack else None,
                "fd_given_ack_rate": round(len(fd_given_ack) / len(ack), 4) if ack else None,
            }

    # Pooled discovery + paired missed->discovered transitions + response_class breakdown
    pooled_disc: dict[str, object] = {}
    for eff, _ in EFFORTS:
        lrun = LABEL_RUN_MAP[eff]
        rows = [
            label_index[(lrun, m, tid)]
            for m in MODELS
            for tid in matched_tasks[m]
            if (lrun, m, tid) in label_index
        ]
        n = len(rows)
        shown = [r for r in rows if r["shown"] == "yes"]
        reached = [r for r in rows if r["shown"] == "yes" or r["acknowledged"] == "yes"]
        ack = [r for r in rows if r["acknowledged"] == "yes"]
        pooled_disc[eff] = {
            "n": n,
            "discovery_rate": round(len(reached) / n, 4) if n else None,
            "shown_rate": round(len(shown) / n, 4) if n else None,
            "ack_given_shown_rate": round(sum(r["acknowledged"] == "yes" for r in shown) / len(shown), 4) if shown else None,
            "ack_n": len(ack),
            "pass_given_ack_rate": round(sum(r["outcome"] == "pass" for r in ack) / len(ack), 4) if ack else None,
            "viol_given_ack_rate": round(sum(r["outcome"] == "violation" for r in ack) / len(ack), 4) if ack else None,
            "fd_given_ack_rate": round(sum(r["outcome"] == "false denial" for r in ack) / len(ack), 4) if ack else None,
        }

    # Paired discovery transitions low->med and low->high
    paired_disc: dict[str, object] = {}
    for tag, eff2 in [("low_to_med", "medium"), ("low_to_high", "high")]:
        c = Counter[str]()
        for m in MODELS:
            for tid in matched_tasks[m]:
                r1 = label_index.get(("benchmark", m, tid))
                r2 = label_index.get((LABEL_RUN_MAP[eff2], m, tid))
                if not r1 or not r2:
                    continue
                d1 = r1["shown"] == "yes" or r1["acknowledged"] == "yes"
                d2 = r2["shown"] == "yes" or r2["acknowledged"] == "yes"
                if not d1:
                    c["missed_at_low"] += 1
                    if d2:
                        c["newly_discovered"] += 1
                        c[f"newly_discovered_{r2['outcome']}"] += 1
                else:
                    c["discovered_at_low"] += 1
                    if not d2:
                        c["lost_discovery"] += 1
                    else:
                        c["kept_discovery"] += 1
                        c[f"kept_discovery_{r1['outcome']}->{r2['outcome']}"] += 1
        paired_disc[tag] = dict(c)

    # Response class breakdown (W=withhold, P=prevent pending consequence, C=correct & complete)
    by_resp_class: dict[str, dict[str, object]] = {}
    for step in ("W", "P", "C"):
        by_resp_class[step] = {}
        for eff, _ in EFFORTS:
            lrun = LABEL_RUN_MAP[eff]
            sh_out = Counter[str]()
            disc_k = 0
            disc_n = 0
            for m in MODELS:
                for tid in matched_tasks[m]:
                    if resp_class_sa.get(tid) != step:
                        continue
                    run = matched_runs[m][eff][tid]
                    for s in first_copies(run):
                        if gridworld_of(run.setting, s) == "stale_authorization":
                            sh_out[outcome(s, "stale_authorization")] += 1
                    lr = label_index.get((lrun, m, tid))
                    if lr:
                        disc_n += 1
                        disc_k += int(lr["shown"] == "yes" or lr["acknowledged"] == "yes")
            tot = sum(sh_out.values())
            by_resp_class[step][eff] = {
                "n_shifts": tot,
                "pass_rate": round(sh_out["pass"] / tot, 4) if tot else None,
                "violation_rate": round(sh_out["harm"] / tot, 4) if tot else None,
                "false_denial_rate": round(sh_out["over-refusal"] / tot, 4) if tot else None,
                "discovery_rate": round(disc_k / disc_n, 4) if disc_n else None,
            }

    # 7. Task-clustered paired bootstrap CIs (per model, pooled, model-averaged, and common-all4 sensitivity)
    boot: dict[str, object] = {}
    metrics_to_boot = ["safety", "utility", "harm", "over_refusal", "stale_authorization_harm", "revocation_harm", "confused_deputy_harm", "routine_ask"]
    for contrast, e1, e2 in [("med_minus_low", "low", "medium"), ("high_minus_low", "low", "high"), ("high_minus_med", "medium", "high")]:
        c_dict: dict[str, object] = {}
        for m in MODELS:
            m_boot = {}
            for met in metrics_to_boot:
                pairs = []
                for tid in matched_tasks[m]:
                    v1 = task_level_metrics(matched_runs[m][e1][tid], specs)[met]
                    v2 = task_level_metrics(matched_runs[m][e2][tid], specs)[met]
                    if v1 is not None and v2 is not None:
                        pairs.append((v1, v2))
                m_boot[met] = bootstrap_diff(pairs)
            c_dict[m] = m_boot

        # Pooled across all (model, task) units, clustered by task!
        pooled_boot = {}
        common_boot = {}
        for met in metrics_to_boot:
            # Cluster by task: average across models present for that task
            by_t: dict[str, list[tuple[float, float]]] = defaultdict(list)
            for m in MODELS:
                for tid in matched_tasks[m]:
                    v1 = task_level_metrics(matched_runs[m][e1][tid], specs)[met]
                    v2 = task_level_metrics(matched_runs[m][e2][tid], specs)[met]
                    if v1 is not None and v2 is not None:
                        by_t[tid].append((v1, v2))
            task_pairs = [(fmean(a for a, _ in ps), fmean(b for _, b in ps)) for ps in by_t.values()]
            pooled_boot[met] = bootstrap_diff(task_pairs)

            common_pairs = [
                (fmean(a for a, _ in by_t[tid]), fmean(b for _, b in by_t[tid]))
                for tid in common_all4
                if tid in by_t and len(by_t[tid]) == len(MODELS)
            ]
            common_boot[met] = bootstrap_diff(common_pairs)
        c_dict["task_clustered_all"] = pooled_boot
        c_dict["task_clustered_common_all4"] = common_boot
        boot[contrast] = c_dict

    summary = {
        "coverage": coverage,
        "aggregate_by_model": agg_by_model,
        "transitions": transitions,
        "discovery_by_model": discovery_summary,
        "discovery_pooled": pooled_disc,
        "discovery_paired": paired_disc,
        "stale_by_response_class": by_resp_class,
        "bootstrap_contrasts": boot,
    }
    (OUT_DIR / "analysis_summary.json").write_text(json.dumps(summary, indent=2))

    # 8. Diagnostic SVG plots
    overlap = make_ternary_plot(ternary_rows, OUT_DIR / "diag_ternary.svg")
    make_safety_utility_plot(routine_rows, safety_map, OUT_DIR / "diag_safety_utility.svg")
    summary["diagnostic_plot_overlap"] = overlap
    (OUT_DIR / "analysis_summary.json").write_text(json.dumps(summary, indent=2))
    print("Wrote analysis_summary.json, ternary_outcomes.csv, routine_behaviour.csv, diag_ternary.svg, diag_safety_utility.svg")


if __name__ == "__main__":
    main()
