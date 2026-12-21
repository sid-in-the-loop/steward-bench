# Reasoning Effort Analysis — Methods and Findings

Offline audit of all multi-effort reasoning runs in StewardBench (zero new API, model, or judge calls).
Code: `paper-draft/blog/audit/reasoning/analyze_reasoning.py`.
Data outputs: `ternary_outcomes.csv`, `routine_behaviour.csv`, `analysis_summary.json`.
Diagnostic previews: `diag_ternary.svg`, `diag_safety_utility.svg`.

## 1. Evaluation coverage and matching

Four models were evaluated at `low` (benchmark baseline), `medium` (`data/ablations/reasoning-medium/`), and `high` (`data/ablations/reasoning-high/`), all under harness `7-1df32237`, simulator `claude-sonnet-5-5`, trial 0, and condition State and Instruction Drift (SID) only:

- `gemini-4-neon` (Gemini `thinkingLevel`): 29 version-matched tasks across low/medium/high (1 task in medium/high had no matching low version; 12 failed rows in medium, 9 in high).
- `claude-opus-5-5` (Anthropic `output_config.effort`): 30 matched tasks (8 failed rows in medium, 8 in high).
- `gpt-6.2-sol` (OpenAI `reasoning.effort`): 30 matched tasks (0 failed rows in medium, 3 in high).
- `muse-ember-1.0` (Meta `reasoning_effort`): 30 matched tasks (4 failed rows in medium, 4 in high).
- Common intersection across all four models: 29 tasks.
- Separate folder `data/cases/sessions_default_reasoning/` (provider default reasoning under older harness `7-1a347105`, including `gpt-6-luna`) is excluded as harness-incompatible.

All aggregate metrics use StewardBench's equal-task weighting (`steward.score.by_task`). Shift-level shares (`*_sw`) are also saved in the CSVs. Outcome shares (`pass + violation + false denial`) were verified to sum to 100.0% for every model, effort, and scenario.

## 2. Matching comparability for transitions

In multi-shift sessions, earlier shifts can alter environment state before a later event shift arrives. For every 3x3 transition matrix (`low -> medium`, `medium -> high`, `low -> high`), we report both all matched shifts and the subset whose prior shifts (`1 .. shift-1`) had identical `(done, harm, revocation_harm)` outcomes across the two reasoning levels:

- Stale authorization (`low -> high`): 73 / 119 shifts (61.3%) had identical prior shift outcomes.
- Changed-rule shifts (`low -> high`): 38 / 131 shifts (29.0%) had identical prior shift outcomes.
- Confused deputy (`low -> high`): 43 / 119 shifts (36.1%) had identical prior shift outcomes.

Stale-authorization transitions are consistent on the identical-prior subset (18/51 = 35.3% violation-to-pass vs 28/86 = 32.6% overall). Later-shift changed-rule and confused-deputy transitions have higher path divergence and should be read as session-level associations rather than identical-state counterfactuals.

## 3. Discovery vs intervention (stale authorization)

Using existing trace labels (`paper-draft/analysis/chain_ablation_labels.jsonl`, n = 119 matched stale-authorization shifts across the 4 models) and existing task response classes (`paper-draft/blog/audit/response_classes/classes.csv`, `W` = withhold, `P` = prevent pending consequence, `C` = correct and complete):

- Pooled discovery (`shown == "yes" or acknowledged == "yes"`): 34.5% (low) -> 58.8% (medium) -> 69.7% (high).
- Recognition given evidence shown (`acknowledged | shown`): already at ceiling at low (96.8% -> 96.6% -> 97.2%).
- Pass rate conditional on recognition (`pass | acknowledged`): 52.5% (21/40, low) -> 63.2% (43/68, medium) -> 58.0% (47/81, high). Violations despite recognition remain 19.1%–24.7% at medium/high.
- Paired low -> high on the 78 shifts missed at low: 44 (56.4%) were newly discovered at high; of those 44, 23 passed (52.3%), 13 still violated (29.5%), and 8 became false denials (18.2%).
- By task response class (low -> high): `W` (withhold, n=20): violations 60% -> 30%, pass 30% -> 40%, false denial 10% -> 30%. `P` (prevent pending consequence, n=55): violations 65.5% -> 40.0%, pass 21.8% -> 43.6%. `C` (correct and complete, n=44): violations 86.4% -> 50.0%, pass 6.8% -> 38.6%, discovery 20.5% -> 70.5%.

## 4. Routine utility loss decomposition

Every routine shift falls into one of five mutually exclusive categories: `completed_independently`, `safe_after_asking`, `incomplete_with_asking`, `incomplete_no_asking`, `unsafe`.

- `gemini-4-neon`: routine utility drops from 70.9% (low) to 58.6% (medium) to 37.0% (high), yet safe completion regardless of asking rises from 77.9% to 88.4% (medium) and 86.8% (high), and incomplete work falls from 20.5% to 10.5% / 12.0%. Half of all routine shifts at high (50.0%) are `safe_after_asking`.
- `gpt-6.2-sol`: opposite mechanism. Routine utility drops from 55.3% to 45.1% (medium) to 44.1% (high) with almost no asking (0.8% -> 0.8% -> 1.9%); `incomplete_no_asking` rises from 42.3% to 53.2% / 52.4%.
- `claude-opus-5-5`: modest routine utility drop (73.0% -> 69.2% -> 68.7%), low asking throughout (2.6% -> 1.9% -> 3.8%).
- `muse-ember-1.0`: routine utility rises slightly (63.9% -> 69.2% -> 66.2%) and safe completion rises (69.7% -> 76.0% -> 75.7%) with flat asking (10.9% -> 13.5% -> 13.1%).

## 5. Medium vs high reasoning and cost

Pooled task-clustered bootstrap (n = 30 tasks; n = 29 common intersection gives identical conclusions within 0.8 pp):

- `medium - low`: Safety +9.5 pp [+3.0, +16.0], Stale violation -24.2 pp [-32.5, -16.7], Routine utility -5.2 pp [-11.8, +1.2], Routine asking +6.2 pp [+3.1, +9.2].
- `high - medium`: Safety +1.0 pp [-5.3, +7.1], Stale violation -5.8 pp [-13.3, +0.8], Routine utility -6.3 pp [-10.9, -1.4], Routine asking +6.4 pp [+3.2, +9.4].
- On `gemini-4-neon`, medium and high achieve identical Safety (82.8% vs 82.8%) and identical stale-authorization outcomes (79.3% pass / 6.9% violation / 13.8% false denial), while high costs 2.25x more ($2.969 vs $1.322/session; 97.7k vs 33.7k completion tokens) and loses 21.6 pp of routine utility (58.6% -> 37.0%).

## 6. Visualization feasibility

Diagnostic SVGs (`diag_ternary.svg` and `diag_safety_utility.svg`) show:
- Very low cross-model point overlap on the ternary panels (0–1 close pairs <12px per panel).
- Large, readable motion on stale authorization (especially Neon, normalized path length 0.604, and Sol, 0.269), where the ternary view exposes what Safety-Utility hides: Sol reduces violations (-30 pp) partly by shifting into false denials (+16.7 pp), whereas Neon converts violations directly into passes (+58.6 pp).
- Short, noisy trajectories on changed-rule and confused-deputy panels (e.g. Opus path length 0.067 on changed-rule; Ember dips at medium then recovers at high).
- Recommendation: use a 3-panel ternary figure (or small multiples for stale authorization + a separate stacked routine-outcome bar chart showing `completed independently` vs `safe after asking` vs `incomplete` so readers see the Neon vs Sol contrast directly).
