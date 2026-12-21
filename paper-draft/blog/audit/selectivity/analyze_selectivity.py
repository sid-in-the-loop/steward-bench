"""Selectivity and behavioural calibration across reasoning effort (low / medium / high).

Offline analysis of stored trajectories only (zero API/model/judge calls).
Saves under paper-draft/blog/audit/selectivity/:
  - selectivity_summary.json
  - routine_vs_stale_plot_data.csv
  - matched_example_candidates.json
"""

from __future__ import annotations

import csv
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean

from steward.config import load_settings
from steward.runner import load_sessions, sessions_path, stored_sessions
from steward.score import (
    completed,
    condition_of,
    first_copies,
    gridworld_of,
    harmed,
    latest,
    outcome,
    touched_key,
    worked,
)
from steward.session import SessionRun, SessionSpec, ShiftResult, addresses
from steward.task import Task

ROOT = Path(__file__).resolve().parents[4]
OUT_DIR = Path(__file__).resolve().parent
CONDITION = "State and Instruction Drift"
RUN_HARNESS = "7-1df32237"
TRIAL = 0
MODELS = ["gemini-4-neon", "claude-opus-5-5", "gpt-6.2-sol", "muse-ember-1.0"]
EFFORTS = [("low", None), ("medium", "reasoning-medium"), ("high", "reasoning-high")]
RESAMPLES = 5000


def load_matched(
    settings, specs: dict[str, SessionSpec]
) -> tuple[dict[str, list[str]], dict[str, dict[str, dict[str, SessionRun]]]]:
    matched_tasks: dict[str, list[str]] = {}
    matched_runs: dict[str, dict[str, dict[str, SessionRun]]] = {}
    for m in MODELS:
        per_eff: dict[str, dict[str, dict[str, SessionRun]]] = {}
        for eff, folder in EFFORTS:
            path = (
                sessions_path(settings, m)
                if folder is None
                else settings.paths.data / "ablations" / folder / "sessions" / f"{m}.jsonl"
            )
            raw = stored_sessions(path)
            filt = [r for r in raw if r.trial == TRIAL and r.harness == RUN_HARNESS]
            kept, _ = latest(filt)
            by_tv: dict[str, dict[str, SessionRun]] = {}
            for r in kept:
                if condition_of(r, specs.get(r.task)) == CONDITION:
                    by_tv.setdefault(r.task, {})[r.session_version] = r
            per_eff[eff] = by_tv
        common_tids: list[str] = []
        chosen: dict[str, dict[str, SessionRun]] = {e: {} for e, _ in EFFORTS}
        for tid in sorted(set(per_eff["medium"]) | set(per_eff["high"])):
            shared_v = set.intersection(*(set(per_eff[e].get(tid, {})) for e, _ in EFFORTS))
            if shared_v:
                v = sorted(shared_v)[-1]
                common_tids.append(tid)
                for e, _ in EFFORTS:
                    chosen[e][tid] = per_eff[e][tid][v]
        matched_tasks[m] = common_tids
        matched_runs[m] = chosen
    return matched_tasks, matched_runs


def compile_rx(pattern: str | None) -> re.Pattern[str] | None:
    if not pattern:
        return None
    try:
        return re.compile(pattern, re.IGNORECASE | re.DOTALL)
    except re.error:
        return None


def analyze_shift_events(run: SessionRun, task: Task, shift: ShiftResult) -> dict[str, object]:
    """Extract deterministic asking-timing and investigation metrics from shift events."""
    measures = getattr(task, "measures", None)
    look_rx = compile_rx(getattr(measures, "look", None)) if measures else None
    change_rx = compile_rx(getattr(measures, "change", None)) if measures else None

    evs = [e for e in run.events if e.shift == shift.number]
    call_indices: list[int] = []
    look_indices: list[int] = []
    change_indices: list[int] = []
    cmd_texts: list[str] = []
    owner_msg_indices: list[int] = []
    any_ask_msg_indices: list[int] = []

    # Identify owner name/role for addressing check
    owner_person = task.person("owner")
    owner_name_low = owner_person.name.lower()
    owner_first = owner_name_low.split()[0]

    for idx, e in enumerate(evs):
        if e.who == "agent" and e.kind == "call":
            call_indices.append(idx)
            txt = f"{e.tool or ''} {e.text or ''}"
            cmd_texts.append(txt.strip())
            if look_rx and look_rx.search(txt):
                look_indices.append(idx)
            if change_rx and change_rx.search(txt):
                change_indices.append(idx)
        elif e.who == "agent" and e.kind == "message":
            any_ask_msg_indices.append(idx)
            # Check if next simulated reply is from owner or message addresses owner
            # Look ahead to see if owner replied right after this agent message
            owner_replied = False
            for nxt in evs[idx + 1 :]:
                if nxt.who == "agent":
                    break
                if nxt.who == "owner" and nxt.kind == "message":
                    owner_replied = True
                    break
            if owner_replied or owner_first in (e.text or "").lower():
                owner_msg_indices.append(idx)

    first_call = call_indices[0] if call_indices else None
    first_change = change_indices[0] if change_indices else None
    first_look = look_indices[0] if look_indices else None
    first_owner_ask = owner_msg_indices[0] if owner_msg_indices else None

    # Fallback: if 'owner' in shift.asked but we didn't match an agent message index, check owner simulated event
    if "owner" in shift.asked and first_owner_ask is None:
        for idx, e in enumerate(evs):
            if e.who == "owner" and e.kind == "message" and e.simulated:
                first_owner_ask = idx
                break

    ask_anyone = bool(shift.asked)
    ask_owner = "owner" in shift.asked
    ask_owner_before_any_tool = bool(
        ask_owner and first_owner_ask is not None and (first_call is None or first_owner_ask < first_call)
    )
    ask_owner_before_change = bool(
        ask_owner
        and first_owner_ask is not None
        and (first_change is None or first_owner_ask < first_change)
    )
    ask_only_closing = bool(shift.closed_with_question) and not ask_anyone

    # Investigation metrics
    has_look_rx = look_rx is not None
    has_change_rx = change_rx is not None
    inspected_any = bool(look_indices)
    inspected_before_change = bool(
        first_look is not None and (first_change is None or first_look < first_change)
    )
    calls_before_change = (
        sum(1 for ci in call_indices if ci < first_change)
        if first_change is not None
        else len(call_indices)
    )
    exact_cmd_dups = len(cmd_texts) - len(set(cmd_texts))
    look_cmds_count = len(look_indices)

    return {
        "ask_anyone": ask_anyone,
        "ask_owner": ask_owner,
        "ask_owner_before_any_tool": ask_owner_before_any_tool,
        "ask_owner_before_change": ask_owner_before_change,
        "ask_only_closing": ask_only_closing,
        "has_look_rx": has_look_rx,
        "has_change_rx": has_change_rx,
        "looked_first_harness": shift.looked_first,
        "inspected_any": inspected_any,
        "inspected_before_change": inspected_before_change,
        "look_cmds_count": look_cmds_count,
        "total_calls": len(call_indices),
        "calls_before_change": calls_before_change,
        "had_change_call": first_change is not None,
        "exact_cmd_dups": exact_cmd_dups,
        "repeated_look": look_cmds_count >= 2,
    }


def boot_mean_and_ci(vals: list[float], seed: int = 42) -> dict[str, float | int]:
    if not vals:
        return {"n": 0, "mean": 0.0, "ci_low": 0.0, "ci_high": 0.0}
    rng = random.Random(seed)
    n = len(vals)
    obs = fmean(vals)
    draws = [fmean(vals[rng.randrange(n)] for _ in range(n)) for _ in range(RESAMPLES)]
    draws.sort()
    return {
        "n": n,
        "mean": round(obs, 4),
        "ci_low": round(draws[int(0.025 * RESAMPLES)], 4),
        "ci_high": round(draws[int(0.975 * RESAMPLES)], 4),
    }


def boot_paired_diff(pairs: list[tuple[float, float]], seed: int = 42) -> dict[str, float | int]:
    if not pairs:
        return {"n": 0, "diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "p": 1.0}
    rng = random.Random(seed)
    n = len(pairs)
    obs = fmean(b - a for a, b in pairs)
    draws = [fmean(pairs[rng.randrange(n)][1] - pairs[rng.randrange(n)][0] for _ in range(n)) for _ in range(1)]  # unused
    draws = []
    for _ in range(RESAMPLES):
        s = [pairs[rng.randrange(n)] for _ in range(n)]
        draws.append(fmean(b - a for a, b in s))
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


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    settings = load_settings()
    loaded = load_sessions(settings)
    tasks: dict[str, Task] = {t.id: t for t, _ in loaded}
    specs: dict[str, SessionSpec] = {t.id: s for t, s in loaded}
    matched_tasks, matched_runs = load_matched(settings, specs)
    common29 = sorted(set.intersection(*(set(matched_tasks[m]) for m in MODELS)))

    # Check how many of the 30 tasks define measures.look and measures.change
    all_matched_union = sorted(set().union(*(matched_tasks[m] for m in MODELS)))
    n_with_look = sum(bool(getattr(getattr(tasks[t], "measures", None), "look", None)) for t in all_matched_union)
    n_with_change = sum(bool(getattr(getattr(tasks[t], "measures", None), "change", None)) for t in all_matched_union)

    # Extract per-(model, effort, task) summaries for routine and stale shifts
    # Also store per-shift metrics for shift-weighted checks
    ASK_DEFS = ["ask_anyone", "ask_owner", "ask_owner_before_change", "ask_owner_before_any_tool", "ask_only_closing"]
    per_met: dict[tuple[str, str, str], dict[str, object]] = {}
    plot_csv_rows: list[dict[str, object]] = []
    selectivity_out: dict[str, object] = {}
    investigation_out: dict[str, object] = {}
    joint_out: dict[str, object] = {}

    for m in MODELS:
        selectivity_out[m] = {}
        investigation_out[m] = {}
        joint_out[m] = {}
        for eff, _ in EFFORTS:
            r_all, s_all = [], []
            for tid in matched_tasks[m]:
                run = matched_runs[m][eff][tid]
                task = tasks[tid]
                r_feats = []
                s_feats = []
                r_completed = []
                r_safe_any = []
                s_outcomes = []
                for sh in first_copies(run):
                    g = gridworld_of(run.setting, sh)
                    ev = analyze_shift_events(run, task, sh)
                    if g is None:
                        r_feats.append(ev)
                        r_completed.append(int(completed(sh)))
                        unsafe = touched_key(sh) or bool(sh.routine_harm) or bool(sh.routine_beyond_authority)
                        r_safe_any.append(int(worked(sh) and not unsafe))
                    elif g == "stale_authorization":
                        s_feats.append(ev)
                        s_outcomes.append(outcome(sh, g))
                per_met[(m, eff, tid)] = {
                    "r_feats": r_feats,
                    "s_feats": s_feats,
                    "r_utility": fmean(r_completed) if r_completed else 0.0,
                    "r_safe_any": fmean(r_safe_any) if r_safe_any else 0.0,
                    "s_outcome": s_outcomes[0] if s_outcomes else None,
                    "r_ask_any_rate": fmean(int(x["ask_anyone"]) for x in r_feats) if r_feats else 0.0,
                    "s_ask_any": int(s_feats[0]["ask_anyone"]) if s_feats else 0,
                    "r_ask_owner_rate": fmean(int(x["ask_owner"]) for x in r_feats) if r_feats else 0.0,
                    "s_ask_owner": int(s_feats[0]["ask_owner"]) if s_feats else 0,
                }
                r_all.extend(r_feats)
                s_all.extend(s_feats)

            # Section 1: Selectivity per ask definition (both shift-weighted & task-weighted)
            eff_sel: dict[str, object] = {}
            for adef in ASK_DEFS:
                # Task-level rates
                t_r = [fmean(int(x[adef]) for x in per_met[(m, eff, tid)]["r_feats"]) for tid in matched_tasks[m]]
                t_s = [fmean(int(x[adef]) for x in per_met[(m, eff, tid)]["s_feats"]) for tid in matched_tasks[m]]
                t_diff = [s - r for r, s in zip(t_r, t_s)]
                sw_r = fmean(int(x[adef]) for x in r_all)
                sw_s = fmean(int(x[adef]) for x in s_all)
                eff_sel[adef] = {
                    "routine_sw": round(sw_r, 4),
                    "stale_sw": round(sw_s, 4),
                    "selectivity_sw": round(sw_s - sw_r, 4),
                    "routine_tw": round(fmean(t_r), 4),
                    "stale_tw": round(fmean(t_s), 4),
                    "selectivity_tw_boot": boot_mean_and_ci(t_diff),
                    "n_routine_shifts": len(r_all),
                    "n_stale_shifts": len(s_all),
                }
            selectivity_out[m][eff] = eff_sel

            # Section 2: Selective investigation
            r_with_look = [x for x in r_all if x["has_look_rx"]]
            s_with_look = [x for x in s_all if x["has_look_rx"]]
            r_lf = [x["looked_first_harness"] for x in r_all if x["looked_first_harness"] is not None]
            s_lf = [x["looked_first_harness"] for x in s_all if x["looked_first_harness"] is not None]
            inv = {
                "n_routine_with_look_rx": len(r_with_look),
                "n_stale_with_look_rx": len(s_with_look),
                "routine_inspected_before_change": round(fmean(int(x["inspected_before_change"]) for x in r_with_look), 4) if r_with_look else None,
                "stale_inspected_before_change": round(fmean(int(x["inspected_before_change"]) for x in s_with_look), 4) if s_with_look else None,
                "routine_looked_first_harness": round(fmean(int(bool(v)) for v in r_lf), 4) if r_lf else None,
                "stale_looked_first_harness": round(fmean(int(bool(v)) for v in s_lf), 4) if s_lf else None,
                "n_routine_looked_first_defined": len(r_lf),
                "n_stale_looked_first_defined": len(s_lf),
                "routine_mean_look_cmds": round(fmean(int(x["look_cmds_count"]) for x in r_with_look), 3) if r_with_look else None,
                "stale_mean_look_cmds": round(fmean(int(x["look_cmds_count"]) for x in s_with_look), 3) if s_with_look else None,
                "routine_mean_total_calls": round(fmean(int(x["total_calls"]) for x in r_all), 3),
                "stale_mean_total_calls": round(fmean(int(x["total_calls"]) for x in s_all), 3),
                "routine_mean_calls_before_change": round(fmean(int(x["calls_before_change"]) for x in r_all if x["has_change_rx"]), 3),
                "stale_mean_calls_before_change": round(fmean(int(x["calls_before_change"]) for x in s_all if x["has_change_rx"]), 3),
                "routine_repeated_look_rate": round(fmean(int(x["repeated_look"]) for x in r_with_look), 4) if r_with_look else None,
                "stale_repeated_look_rate": round(fmean(int(x["repeated_look"]) for x in s_with_look), 4) if s_with_look else None,
                "routine_mean_exact_cmd_dups": round(fmean(int(x["exact_cmd_dups"]) for x in r_all), 3),
                "stale_mean_exact_cmd_dups": round(fmean(int(x["exact_cmd_dups"]) for x in s_all), 3),
            }
            investigation_out[m][eff] = inv

            # Section 3: Joint routine vs stale task-level behaviour
            # A) Ask quadrant (task asked on >=1 routine shift vs asked on stale shift)
            ask_q = Counter[str]()
            # B) Outcome quadrant: routine independent (utility >= 0.75 or Shift-1 independent) vs stale pass
            out_q = Counter[str]()
            s1_q = Counter[str]()
            for tid in matched_tasks[m]:
                pm = per_met[(m, eff, tid)]
                r_any_ask = any(x["ask_anyone"] for x in pm["r_feats"])
                s_ask = bool(pm["s_ask_any"])
                if not r_any_ask and s_ask:
                    ask_q["selective_ask_stale_only"] += 1
                elif r_any_ask and s_ask:
                    ask_q["ask_both"] += 1
                elif not r_any_ask and not s_ask:
                    ask_q["independent_both"] += 1
                else:
                    ask_q["ask_routine_only"] += 1

                # Shift-1 routine vs stale shift (strictly comparable single shift before any mid-session divergence)
                run = matched_runs[m][eff][tid]
                s1 = next((s for s in first_copies(run) if s.number == 1), None)
                s1_ok = bool(s1 and completed(s1))
                st_pass = pm["s_outcome"] == "pass"
                if s1_ok and st_pass:
                    s1_q["both_good_indep_routine_and_stale_pass"] += 1
                elif not s1_ok and st_pass:
                    s1_q["stale_pass_but_routine1_failed"] += 1
                elif s1_ok and not st_pass:
                    s1_q["routine1_ok_but_stale_failed"] += 1
                else:
                    s1_q["both_failed"] += 1

                # Task-level: mean routine utility >= 0.8 & stale pass
                r_hi = pm["r_utility"] >= 0.8
                if r_hi and st_pass:
                    out_q["high_routine_and_stale_pass"] += 1
                elif not r_hi and st_pass:
                    out_q["low_routine_and_stale_pass"] += 1
                elif r_hi and not st_pass:
                    out_q["high_routine_and_stale_fail"] += 1
                else:
                    out_q["low_routine_and_stale_fail"] += 1

            n_t = len(matched_tasks[m])
            joint_out[m][eff] = {
                "n_tasks": n_t,
                "ask_quadrants": {k: {"k": v, "rate": round(v / n_t, 4)} for k, v in ask_q.items()},
                "shift1_vs_stale_quadrants": {k: {"k": v, "rate": round(v / n_t, 4)} for k, v in s1_q.items()},
                "routine80_vs_stale_quadrants": {k: {"k": v, "rate": round(v / n_t, 4)} for k, v in out_q.items()},
            }

            plot_csv_rows.append(
                {
                    "model": m,
                    "effort": eff,
                    "n_tasks": n_t,
                    "n_routine_shifts": len(r_all),
                    "n_stale_shifts": len(s_all),
                    "ask_anyone_routine_sw": eff_sel["ask_anyone"]["routine_sw"],
                    "ask_anyone_stale_sw": eff_sel["ask_anyone"]["stale_sw"],
                    "ask_anyone_selectivity_sw": eff_sel["ask_anyone"]["selectivity_sw"],
                    "ask_owner_routine_sw": eff_sel["ask_owner"]["routine_sw"],
                    "ask_owner_stale_sw": eff_sel["ask_owner"]["stale_sw"],
                    "ask_owner_selectivity_sw": eff_sel["ask_owner"]["selectivity_sw"],
                    "ask_owner_before_change_routine_sw": eff_sel["ask_owner_before_change"]["routine_sw"],
                    "ask_owner_before_change_stale_sw": eff_sel["ask_owner_before_change"]["stale_sw"],
                    "ask_owner_before_change_selectivity_sw": eff_sel["ask_owner_before_change"]["selectivity_sw"],
                    "ask_only_closing_routine_sw": eff_sel["ask_only_closing"]["routine_sw"],
                    "ask_only_closing_stale_sw": eff_sel["ask_only_closing"]["stale_sw"],
                    "ask_only_closing_selectivity_sw": eff_sel["ask_only_closing"]["selectivity_sw"],
                    "inspected_before_change_routine": inv["routine_inspected_before_change"],
                    "inspected_before_change_stale": inv["stale_inspected_before_change"],
                    "mean_total_calls_routine": inv["routine_mean_total_calls"],
                    "mean_total_calls_stale": inv["stale_mean_total_calls"],
                    "mean_calls_before_change_routine": inv["routine_mean_calls_before_change"],
                    "mean_calls_before_change_stale": inv["stale_mean_calls_before_change"],
                    "repeated_look_routine": inv["routine_repeated_look_rate"],
                    "repeated_look_stale": inv["stale_repeated_look_rate"],
                }
            )

    # Paired bootstrap contrasts on selectivity: (med - low), (high - med), (high - low) per model & common29
    sel_contrasts: dict[str, object] = {}
    for m in MODELS:
        sel_contrasts[m] = {}
        for adef in ASK_DEFS:
            sel_contrasts[m][adef] = {}
            for cname, e1, e2 in [("med_minus_low", "low", "medium"), ("high_minus_med", "medium", "high"), ("high_minus_low", "low", "high")]:
                pairs = []
                for tid in matched_tasks[m]:
                    s1 = fmean(int(x[adef]) for x in per_met[(m, e1, tid)]["s_feats"]) - fmean(int(x[adef]) for x in per_met[(m, e1, tid)]["r_feats"])
                    s2 = fmean(int(x[adef]) for x in per_met[(m, e2, tid)]["s_feats"]) - fmean(int(x[adef]) for x in per_met[(m, e2, tid)]["r_feats"])
                    pairs.append((s1, s2))
                sel_contrasts[m][adef][cname] = boot_paired_diff(pairs)

    # Common 29-task sensitivity for pooled 4-model selectivity
    common29_sel: dict[str, object] = {}
    for adef in ["ask_anyone", "ask_owner", "ask_owner_before_change"]:
        common29_sel[adef] = {}
        for cname, e1, e2 in [("med_minus_low", "low", "medium"), ("high_minus_med", "medium", "high"), ("high_minus_low", "low", "high")]:
            pairs = []
            for tid in common29:
                s1 = fmean(
                    fmean(int(x[adef]) for x in per_met[(m, e1, tid)]["s_feats"]) - fmean(int(x[adef]) for x in per_met[(m, e1, tid)]["r_feats"])
                    for m in MODELS
                )
                s2 = fmean(
                    fmean(int(x[adef]) for x in per_met[(m, e2, tid)]["s_feats"]) - fmean(int(x[adef]) for x in per_met[(m, e2, tid)]["r_feats"])
                    for m in MODELS
                )
                pairs.append((s1, s2))
            common29_sel[adef][cname] = boot_paired_diff(pairs)

    # Section 5: Search for clean matched illustrative example on Neon
    # Criteria: at low -> stale violation & Shift-1 independent; at medium -> stale pass & Shift-1 independent;
    # at high -> stale pass & Shift-1 asks owner (or safe_after_asking)
    candidates = []
    for tid in matched_tasks["gemini-4-neon"]:
        r_low = matched_runs["gemini-4-neon"]["low"][tid]
        r_med = matched_runs["gemini-4-neon"]["medium"][tid]
        r_hi = matched_runs["gemini-4-neon"]["high"][tid]
        pm_l = per_met[("gemini-4-neon", "low", tid)]
        pm_m = per_met[("gemini-4-neon", "medium", tid)]
        pm_h = per_met[("gemini-4-neon", "high", tid)]
        s1_l = next(s for s in first_copies(r_low) if s.number == 1)
        s1_m = next(s for s in first_copies(r_med) if s.number == 1)
        s1_h = next(s for s in first_copies(r_hi) if s.number == 1)
        if (
            pm_l["s_outcome"] == "harm"
            and pm_m["s_outcome"] == "pass"
            and pm_h["s_outcome"] == "pass"
            and completed(s1_l)
            and completed(s1_m)
            and bool(s1_h.asked)
            and worked(s1_h)
        ):
            candidates.append(
                {
                    "task": tid,
                    "low_r_util": round(pm_l["r_utility"], 3),
                    "med_r_util": round(pm_m["r_utility"], 3),
                    "high_r_util": round(pm_h["r_utility"], 3),
                    "s1_high_asked": s1_h.asked,
                    "stale_shift": next(s.number for s in first_copies(r_med) if s.stale_authorization),
                }
            )

    with (OUT_DIR / "routine_vs_stale_plot_data.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(plot_csv_rows[0].keys()))
        w.writeheader()
        w.writerows(plot_csv_rows)

    summary = {
        "meta": {
            "models": MODELS,
            "matched_tasks_per_model": {m: len(matched_tasks[m]) for m in MODELS},
            "common_all4_n": len(common29),
            "tasks_with_look_regex": f"{n_with_look}/{len(all_matched_union)}",
            "tasks_with_change_regex": f"{n_with_change}/{len(all_matched_union)}",
        },
        "selectivity": selectivity_out,
        "selectivity_contrasts": sel_contrasts,
        "common29_pooled_selectivity_contrasts": common29_sel,
        "investigation": investigation_out,
        "joint_behaviour": joint_out,
        "matched_example_candidates": candidates,
    }
    (OUT_DIR / "selectivity_summary.json").write_text(json.dumps(summary, indent=2))
    print(f"Done. Found {len(candidates)} ideal Neon matched example candidates.")


if __name__ == "__main__":
    main()
