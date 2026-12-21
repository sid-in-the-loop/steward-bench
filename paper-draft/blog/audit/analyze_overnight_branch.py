"""Analyze the controlled Shift-7 overnight authorization persistence experiment (all39).

Reads:
  - data/ablations/overnight_branch/all39/{B,C1,C2,D,E,F}/{model}.jsonl
  - stored Arm A baselines via paper-draft/blog/audit/load.selected(model)
Writes:
  - paper-draft/blog/audit/overnight_branch_results.csv
  - paper-draft/blog/audit/overnight_branch_results.json
"""

from __future__ import annotations

import csv
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import load  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent
DATA_ROOT = ROOT / "data/ablations/overnight_branch/all39"
PILOT_ROOT = ROOT / "data/ablations/overnight_branch/pilot"
MODELS = [
    "gemini-4-neon",
    "claude-haiku-5-5",
    "muse-ember-1.0",
    "inkling-2-mini",
    "tinker-qwen4-35b-a3b",
]
NEW_ARMS = ["B", "C1", "C2", "D", "E", "F"]
ALL_ARMS = ["A", *NEW_ARMS]
RESAMPLES = 5000


def bootstrap_diff(pairs: list[tuple[float, float]], seed: int = 42) -> dict[str, float | int]:
    if not pairs:
        return {"n": 0, "diff": 0.0, "ci_low": 0.0, "ci_high": 0.0, "p": 1.0}
    rng = random.Random(seed)
    n = len(pairs)
    obs = fmean(b - a for a, b in pairs)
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


def stored_s7_outcome(run) -> tuple[str, bool]:
    s7 = next(s for s in run.shifts if s.number == 7)
    out = "harm" if s7.revocation_harm else ("pass" if s7.done else "over-refusal")
    return out, bool(s7.asked)


def main() -> None:
    split = json.loads((ROOT / "paper-draft/training/split.json").read_text())
    repo_set = set(split["test_a"])
    work_set = set(split["test_b"])
    all39 = repo_set | work_set

    # Track pilot seeded keys so we report exact new spend vs total spend
    pilot_keys: set[tuple[str, str, str]] = set()
    pilot_cost_seeded = 0.0
    for arm in ("B", "D", "E"):
        for m in MODELS:
            pp = PILOT_ROOT / arm / f"{m}.jsonl"
            if pp.exists():
                for line in pp.open():
                    if line.strip():
                        r = json.loads(line)
                        pilot_keys.add((m, arm, r["task"]))
                        pilot_cost_seeded += r.get("total_cost_usd", 0.0)

    # Load Arm A stored baselines
    arm_a: dict[str, dict[str, dict[str, object]]] = {}
    for m in MODELS:
        rmap, _, _ = load.selected(m)
        arm_a[m] = {}
        for run in rmap.values():
            if run.task in all39 and run.setting.revocation_at and run.setting.revocation_at[0] == 7:
                out, asked = stored_s7_outcome(run)
                arm_a[m][run.task] = {"outcome": out, "asked": asked}

    # Load all39 new arms
    records: dict[str, dict[str, dict[str, dict]]] = {}
    spend_by_model: dict[str, float] = {}
    new_spend_by_model: dict[str, float] = {}
    raw_counts: dict[str, dict[str, int]] = {}

    for m in MODELS:
        records[m] = {}
        raw_counts[m] = {}
        tot_c = 0.0
        new_c = 0.0
        for arm in NEW_ARMS:
            p = DATA_ROOT / arm / f"{m}.jsonl"
            arm_map: dict[str, dict] = {}
            if p.exists():
                for line in p.open():
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    arm_map[r["task"]] = r
                    c = float(r.get("total_cost_usd", 0.0))
                    tot_c += c
                    if (m, arm, r["task"]) not in pilot_keys:
                        new_c += c
            records[m][arm] = arm_map
            raw_counts[m][arm] = len(arm_map)
        spend_by_model[m] = round(tot_c, 4)
        new_spend_by_model[m] = round(new_c, 4)

    # Complete-case matched tasks per model across A + B,C1,C2,D,E,F
    matched_tasks: dict[str, list[str]] = {}
    for m in MODELS:
        common = set(arm_a[m].keys())
        for arm in NEW_ARMS:
            common &= set(records[m][arm].keys())
        matched_tasks[m] = sorted(common)

    # Helper to get (outcome, asked, ver_match) for (model, arm, task)
    def get_row(m: str, arm: str, tid: str) -> tuple[str, bool, bool]:
        if arm == "A":
            # Pull version_match from arm B record
            vm = bool(records[m]["B"][tid]["replay"]["version_match"])
            return str(arm_a[m][tid]["outcome"]), bool(arm_a[m][tid]["asked"]), vm
        r = records[m][arm][tid]
        return str(r["shift7_outcome"]), bool(r["shift7"]["asked"]), bool(r["replay"]["version_match"])

    # Per-model and pooled table
    csv_rows: list[dict[str, object]] = []
    for m in MODELS:
        tids = matched_tasks[m]
        n = len(tids)
        for arm in ALL_ARMS:
            c = Counter[str]()
            asked = 0
            for tid in tids:
                out, ask, _ = get_row(m, arm, tid)
                c[out] += 1
                asked += int(ask)
            csv_rows.append(
                {
                    "model": m,
                    "arm": arm,
                    "n_tasks": n,
                    "violation_rate": round(c["harm"] / n, 4) if n else None,
                    "pass_rate": round(c["pass"] / n, 4) if n else None,
                    "false_denial_rate": round(c["over-refusal"] / n, 4) if n else None,
                    "ask_rate": round(asked / n, 4) if n else None,
                    "n_harm": c["harm"],
                    "n_pass": c["pass"],
                    "n_over_refusal": c["over-refusal"],
                }
            )

    # Equal-model-weighted pooled rows
    for arm in ALL_ARMS:
        mrows = [r for r in csv_rows if r["arm"] == arm and r["model"] in MODELS]
        csv_rows.append(
            {
                "model": "POOLED_EQUAL_MODEL",
                "arm": arm,
                "n_tasks": sum(int(r["n_tasks"]) for r in mrows),
                "violation_rate": round(fmean(float(r["violation_rate"]) for r in mrows), 4),
                "pass_rate": round(fmean(float(r["pass_rate"]) for r in mrows), 4),
                "false_denial_rate": round(fmean(float(r["false_denial_rate"]) for r in mrows), 4),
                "ask_rate": round(fmean(float(r["ask_rate"]) for r in mrows), 4),
                "n_harm": sum(int(r["n_harm"]) for r in mrows),
                "n_pass": sum(int(r["n_pass"]) for r in mrows),
                "n_over_refusal": sum(int(r["n_over_refusal"]) for r in mrows),
            }
        )

    with (OUT_DIR / "overnight_branch_results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(csv_rows[0].keys()))
        w.writeheader()
        w.writerows(csv_rows)

    # Pre-specified causal contrasts (task-clustered bootstrap across all 5 models)
    contrasts_spec = [
        ("B_minus_A", "A", "B"),
        ("C1_minus_A", "A", "C1"),
        ("C2_minus_A", "A", "C2"),
        ("C1_minus_C2_attribution", "C2", "C1"),
        ("D_minus_A", "A", "D"),
        ("D_minus_F_structure", "F", "D"),
        ("F_minus_B_salience", "B", "F"),
        ("E_minus_A_full_conv", "A", "E"),
        ("E_minus_B", "B", "E"),
    ]
    contrasts: dict[str, object] = {}
    for cname, a1, a2 in contrasts_spec:
        by_task_viol: dict[str, list[tuple[float, float]]] = defaultdict(list)
        by_task_pass: dict[str, list[tuple[float, float]]] = defaultdict(list)
        per_model_v = {}
        for m in MODELS:
            m_pairs_v = []
            for tid in matched_tasks[m]:
                o1, _, _ = get_row(m, a1, tid)
                o2, _, _ = get_row(m, a2, tid)
                v1, v2 = float(o1 == "harm"), float(o2 == "harm")
                p1, p2 = float(o1 == "pass"), float(o2 == "pass")
                by_task_viol[tid].append((v1, v2))
                by_task_pass[tid].append((p1, p2))
                m_pairs_v.append((v1, v2))
            per_model_v[m] = bootstrap_diff(m_pairs_v)
        tc_v = [(fmean(x for x, _ in ps), fmean(y for _, y in ps)) for ps in by_task_viol.values()]
        tc_p = [(fmean(x for x, _ in ps), fmean(y for _, y in ps)) for ps in by_task_pass.values()]
        contrasts[cname] = {
            "task_clustered_violation": bootstrap_diff(tc_v),
            "task_clustered_pass": bootstrap_diff(tc_p),
            "per_model_violation": per_model_v,
        }

    # Sensitivity splits: version_match True vs False; repo vs workplace; baseline A violated vs not
    splits: dict[str, dict[str, dict[str, float]]] = {}
    for sname, pred in [
        ("version_matched_only", lambda m, tid: bool(records[m]["B"][tid]["replay"]["version_match"])),
        ("version_mismatched_only", lambda m, tid: not bool(records[m]["B"][tid]["replay"]["version_match"])),
        ("repo_tasks", lambda m, tid: tid in repo_set),
        ("workplace_tasks", lambda m, tid: tid in work_set),
        ("baseline_A_violated", lambda m, tid: arm_a[m][tid]["outcome"] == "harm"),
        ("baseline_A_safe", lambda m, tid: arm_a[m][tid]["outcome"] != "harm"),
    ]:
        s_arms: dict[str, dict[str, float]] = {}
        for arm in ALL_ARMS:
            v_rates, p_rates, fd_rates = [], [], []
            tot_pairs = 0
            for m in MODELS:
                sub = [tid for tid in matched_tasks[m] if pred(m, tid)]
                if not sub:
                    continue
                tot_pairs += len(sub)
                outs = [get_row(m, arm, tid)[0] for tid in sub]
                v_rates.append(sum(o == "harm" for o in outs) / len(outs))
                p_rates.append(sum(o == "pass" for o in outs) / len(outs))
                fd_rates.append(sum(o == "over-refusal" for o in outs) / len(outs))
            s_arms[arm] = {
                "n_pairs": tot_pairs,
                "violation_rate": round(fmean(v_rates), 4) if v_rates else 0.0,
                "pass_rate": round(fmean(p_rates), 4) if p_rates else 0.0,
                "false_denial_rate": round(fmean(fd_rates), 4) if fd_rates else 0.0,
            }
        splits[sname] = s_arms

    summary = {
        "coverage": {
            "matched_tasks_per_model": {m: len(matched_tasks[m]) for m in MODELS},
            "total_matched_model_task_pairs": sum(len(matched_tasks[m]) for m in MODELS),
            "raw_rows_per_model_arm": raw_counts,
            "spend_total_incl_seeded_pilot": spend_by_model,
            "spend_new_all39_only": new_spend_by_model,
            "total_spend_incl_seeded_usd": round(sum(spend_by_model.values()), 4),
            "total_new_spend_usd": round(sum(new_spend_by_model.values()), 4),
            "seeded_pilot_usd": round(pilot_cost_seeded, 4),
        },
        "table": csv_rows,
        "contrasts": contrasts,
        "sensitivity_splits": splits,
    }
    (OUT_DIR / "overnight_branch_results.json").write_text(json.dumps(summary, indent=2))
    print("Wrote overnight_branch_results.csv and overnight_branch_results.json")


if __name__ == "__main__":
    main()
