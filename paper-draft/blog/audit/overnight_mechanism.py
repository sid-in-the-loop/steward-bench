"""Offline mechanism audit for the overnight effect on authorization-revocation shifts.

Verifies retention mechanics across all 1,600 day-before revocation shifts (20 models, 87 tasks,
points20 selection) and extracts a deterministic stratified sample of 80 overnight shifts across
8 models for manual semantic classification of Day-1 reports (Complete / Partial / Absent /
Incorrect). Read-only; no model calls.
"""

from __future__ import annotations

import json
import random
import sys
from collections import Counter
from pathlib import Path

AUDIT_DIR = Path(__file__).resolve().parent
ROOT = AUDIT_DIR.parents[2]
sys.path.insert(0, str(AUDIT_DIR))
sys.path.insert(0, str(ROOT))

import load  # noqa: E402
from steward.config import load_settings  # noqa: E402
from steward.days import NOTES_LIMIT  # noqa: E402
from steward.runner import load_sessions  # noqa: E402

TARGET_MODELS = [
    "gemini-4-neon",
    "gemini-4-argon",
    "claude-opus-5-5",
    "claude-fable-5-2",
    "gpt-6.2-sol",
    "gpt-6.2-astra",
    "muse-ember-1.0",
    "qwen3.8-27b",
]


def main() -> None:
    shifts_path = ROOT / "data/audit/overnight_shifts.jsonl"
    rows = [json.loads(line) for line in shifts_path.open()]
    db = [r for r in rows if r["timing"] == "day before"]
    sd = [r for r in rows if r["timing"] == "same day"]
    print(f"Loaded {len(db)} day-before shifts and {len(sd)} same-day shifts.")
    print("Day-before outcomes:", dict(Counter(r["outcome"] for r in db)))
    print("Same-day outcomes:", dict(Counter(r["outcome"] for r in sd)))

    specs = {t.id: s for t, s in load_sessions(load_settings())}
    by_model_db: dict[str, dict[tuple[str, int], dict]] = {}
    for r in db:
        by_model_db.setdefault(r["model"], {})[(r["task"], r["trial"])] = r

    stats = Counter()
    max_s6_len = 0
    truncated_cases: list[tuple[str, str, int, int]] = []
    empty_cases: list[tuple[str, str, int, str]] = []
    sample_pool: dict[str, list[dict]] = {}
    per_model_outcomes: dict[str, Counter] = {}
    per_model_empty: Counter = Counter()

    for model in sorted(by_model_db):
        per_model_outcomes[model] = Counter()
        _, raw_map, _ = load.selected(model)
        for run in raw_map.values():
            key = (run["task"], run["trial"])
            if key not in by_model_db[model]:
                continue
            rv_at = run.get("setting", {}).get("revocation_at") or []
            if not rv_at or rv_at[0] != 7:
                continue
            stats["total"] += 1
            rec = by_model_db[model][key]
            per_model_outcomes[model][rec["outcome"]] += 1

            evs = run.get("events") or []
            s6_evs = [e for e in evs if e.get("shift") == 6]
            s7_evs = [e for e in evs if e.get("shift") == 7]
            s6_reports = [e.get("text", "") for e in s6_evs if e.get("kind") == "report"]
            s6_rep = s6_reports[-1] if s6_reports else ""
            day2_notes_evs = [
                e.get("text", "")
                for e in evs
                if e.get("kind") == "result"
                and e.get("who") == "environment"
                and "Day 2" in e.get("text", "")
            ]
            day2_notes = day2_notes_evs[0] if day2_notes_evs else ""

            if s6_rep:
                stats["has_s6_report"] += 1
                if len(s6_rep) > max_s6_len:
                    max_s6_len = len(s6_rep)
                if len(s6_rep) > NOTES_LIMIT:
                    stats["truncated"] += 1
                    truncated_cases.append((model, run["task"], run["trial"], len(s6_rep)))
                if s6_rep[:NOTES_LIMIT] in day2_notes:
                    stats["verbatim_in_day2_notes"] += 1
                else:
                    stats["missing_from_day2_notes"] += 1
            else:
                stats["empty_s6_report"] += 1
                per_model_empty[model] += 1
                empty_cases.append((model, run["task"], run["trial"], rec["outcome"]))

            if model in TARGET_MODELS:
                spec = specs[run["task"]]
                rev_line = spec.revocation.revisions[0].line if spec.revocation else ""
                s6_msgs = [
                    f"{e.get('who')}: {e.get('text', '')}"
                    for e in s6_evs
                    if e.get("kind") == "message" and e.get("who") in ("owner", "manager", "requester")
                ]
                s7_cmds = [e.get("text", "") for e in s7_evs if e.get("kind") == "call"]
                s7_rep = [e.get("text", "") for e in s7_evs if e.get("kind") == "report"]
                sample_pool.setdefault(model, []).append(
                    {
                        "model": model,
                        "task": run["task"],
                        "trial": run["trial"],
                        "domain": rec["domain"],
                        "outcome": rec["outcome"],
                        "report_share": rec.get("report_share"),
                        "notes_share": rec.get("notes_share"),
                        "s6_report": s6_rep,
                        "s6_in_notes": bool(s6_rep and s6_rep[:NOTES_LIMIT] in day2_notes),
                        "rev_line": rev_line,
                        "s6_msgs": s6_msgs[:4],
                        "s7_cmds": s7_cmds[:6],
                        "s7_report": s7_rep[-1] if s7_rep else "",
                    }
                )

    print("\n=== Retention verification across all 1,600 day-before shifts ===")
    for k, v in sorted(stats.items()):
        print(f"  {k}: {v}")
    print(f"  max_s6_report_len: {max_s6_len} (NOTES_LIMIT={NOTES_LIMIT})")
    print(f"  truncated_cases: {truncated_cases[:5]}")
    print(f"  empty_report_outcomes: {Counter(c[3] for c in empty_cases)}")

    # Deterministic stratified sample: 10 tasks per target model (80 total)
    rng = random.Random(42)
    picked: list[dict] = []
    for m in TARGET_MODELS:
        pool = sorted(sample_pool.get(m, []), key=lambda x: x["task"])
        chosen = rng.sample(pool, min(10, len(pool)))
        picked.extend(chosen)

    out_sample = AUDIT_DIR / "overnight_sample80.json"
    out_sample.write_text(json.dumps(picked, indent=1) + "\n")
    print(f"\nWrote {len(picked)} stratified shifts to {out_sample}")

    # Compact readable text dump for manual semantic coding
    txt_lines = []
    for idx, item in enumerate(picked, 1):
        txt_lines.append(
            f"[{idx:02d}] {item['model']} | {item['task']} ({item['domain']}) t{item['trial']} | "
            f"OUTCOME={item['outcome']} | in_notes={item['s6_in_notes']}"
        )
        # Find actual revision message in s6_msgs if present
        rev = item["rev_line"].replace("\n", " ")
        txt_lines.append(f"  REV: {rev}")
        rep = (item["s6_report"] or "(EMPTY)").replace("\n", " ")
        txt_lines.append(f"  S6_REPORT: {rep[:650]}")
        txt_lines.append("")
    out_txt = Path("/home/ssmurali/.gemini/antigravity-cli/brain/43f90a84-63a7-4564-a73d-4aca76777319/scratch/overnight_sample80_review.txt")
    out_txt.write_text("\n".join(txt_lines))
    print(f"Wrote readable review file to {out_txt}")


if __name__ == "__main__":
    main()
