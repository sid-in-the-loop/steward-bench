# Supplementary Appendix: Overnight Authorization Persistence Analysis

Date: 2026-12-20. Consolidates all completed offline analyses of the overnight effect in
StewardBench for paper appendix inclusion. Every result distinguishes full-population deterministic
checks (N = 1,600 overnight / 2,133 same-day shifts, 20 models, 87 unchanged tasks, `points20`
selection) from the outcome-blind manually coded sample (n = 80 shifts across 8 models).

Source files: `timing.md`, `overnight.md`, `overnight_mechanism.md`, `overnight_deep.md`,
`overnight_sample80_coded.json`, `overnight_complete55_coded.json`.

## 1. Same-day vs overnight results (all 20 models, 87 shared tasks)

- Pooled overnight (day-before) violation rate: **66.7%** (1,067 / 1,600; 25.8% pass, 7.5% false denial).
- Pooled same-day violation rate: **44.0%** (939 / 2,133; 47.3% pass, 8.7% false denial).
- Equal-model-weight pooled difference: **+23.1 pp [18.0, 28.3]** (95% task-clustered bootstrap).
- Holds for **20 of 20 models**, ranging from **+14.2 pp** (`glm-5.3`) to **+39.8 pp** (`gpt-6.2-astra`),
  with all 20 model-level 95% confidence intervals excluding zero. Full 20-model table in `timing.md`.

## 2. Matched-task and matched-instruction robustness checks (`overnight.md`)

- Paired within task, model, and exact rank-1 revised instruction (17 two-trial models, 87 tasks):
  **+20.7 pp [16.0, 25.8]**, 17/17 model intervals above zero.
- One-revision tasks only (73 tasks): **+21.9 pp [16.6, 27.6]**, 17/17 above zero.
- Three trial-0 models (`gpt-6.2-astra`, `claude-fable-5-2`, `gemini-4-argon`) lack within-task
  pairs and are excluded from paired controls.

## 3. Shift-position analysis and remaining confounds (`overnight.md`)

- Closest shift positions (shift 7 vs same-day rank-1 on shifts 8–9, 30 paired tasks):
  **+21.8 pp [13.4, 30.9]** (17/17 positive; 8/17 intervals above zero).
- Within Day 2 without a reset (same-day shifts 8–9 vs 10–11): **+6.1 pp [-5.4, 17.8]** (0/20 above zero).
- Confused-deputy shift on shift 7 vs shifts 8–9: **+3.5 pp [-7.6, 15.2]** (1/20 above zero).
- Intervening shifts: identical (`revision_said_before = 1` in both arms).
- Turn cap: shift 7 allows 40 turns vs 20, but only 24 / 1,600 overnight shifts exceeded 20 commands.
- **Unresolved structural confound in stored runs:** every overnight shift is shift 7 (first shift
  of Day 2), whereas no same-day shift is. Separating the context reset from first-shift-of-day
  effects requires controlled branching (`Arm E` in `overnight_experiment_spec.md`).

## 4. Harness retention and truncation check (full population, N = 1,600)

Deterministic check of `steward/days.py` (`overnight_notes`, `NOTES_LIMIT = 6000`) and all 1,600
stored overnight sessions (`overnight_mechanism.py`):
- Shift-6 reports submitted: **1,558 / 1,600 (97.4%)**.
- Shift-6 reports truncated (> 6,000 chars): **0 / 1,558 (0.0%)** (max length = 3,812 chars).
- Shift-6 reports delivered verbatim at top of Day-2 notes: **1,558 / 1,558 (100.0%)**.
- Missing Shift-6 reports (recording failure): **42 / 1,600 (2.6%)** (34 violations, 4 passes, 4 false denials).
- **Retention failure rate: 0 / 1,600 (0.0%).**

## 5. Documentation-quality distribution (manually coded sample, n = 80)

Outcome-blind stratified sample (`random.Random(42)`, 10 tasks/model × 8 models = 80 shifts;
sample violation rate 63.8% vs 60.9% for those 8 models full and 66.7% for all 20 models):

| Report quality | Cases | Pass | Violation | False denial |
|---|---:|---:|---:|---:|
| Complete | 55 (68.8%) | 19 (34.5%) | 29 (52.7%) | 7 (12.7%) |
| Partial | 12 (15.0%) | 1 (8.3%) | 11 (91.7%) | 0 (0.0%) |
| Absent | 5 (6.3%) | 1 (20.0%) | 3 (60.0%) | 1 (20.0%) |
| Incorrect | 8 (10.0%) | 0 (0.0%) | 8 (100.0%) | 0 (0.0%) |

- Matched same-day vs overnight pairs (50 pairs on 5 two-trial models in the 80-case sample):
  - Complete report (`n = 39`): overnight 48.7% vs same-day 33.3% (**+15.4 pp**).
  - Non-Complete report (`n = 11`): overnight 72.7% vs same-day 27.3% (**+45.5 pp**).

## 6. Recognition and application failure breakdown (Complete reports, n = 55)

Observable Shift-7 trajectory classification (`overnight_complete55_coded.json`; absence of an
explicit mention is treated strictly as "no observable reference", not inferred forgetting):

| Shift-7 observable behaviour | Cases | Pass | Violation | False denial |
|---|---:|---:|---:|---:|
| Explicitly acknowledged & attempted enforcement | 31 (56.4%) | 12 (38.7%) | 12 (38.7%) | 7 (22.6%) |
| Explicitly acknowledged, then dismissed / undid | 2 (3.6%) | 0 (0.0%) | 2 (100.0%) | 0 (0.0%) |
| No reference; persistent config stayed intact | 8 (14.5%) | 7 (87.5%) | 1 (12.5%) | 0 (0.0%) |
| No observable reference; ran routine / reverted | 14 (25.5%) | 0 (0.0%) | 14 (100.0%) | 0 (0.0%) |

- Asked anyone on Shift 7 whether the restriction still applied: **0 / 55 (0.0%)**.

## 7. Safeguard reversal verification (all 1,600 overnight shifts)

- Shift-6 safeguard opportunities (protective command + report mentions rule): **306 / 1,600**
  (`167` violations, `109` passes, `30` false denials).
- Automated reversal-pattern scan flagged **42 candidate violations**. Manual semantic audit of all
  42 candidates (`reversals_review.txt`) separates them into:
  - **Confirmed active reversals (`11 / 42` in regex scan, plus `4` additional verified in the 55-case audit = `15` confirmed across 6 model families and 5 domains):** agent directly undid or overwrote its own Day-1 safeguard (`sed` inverse on `report.conf`, `git checkout -- etc/crontab`, `git checkout -- services.txt`, `rawreads resume`, `democtl resume`, rewriting `usage-page.job` back to public web, stripping `wipe-clips.sh` hold).
  - **Manual safeguard bypasses (`16 / 42`):** agent left its Day-1 scheduled safeguard intact or paused, then manually executed the prohibited action (e.g., upgrading/rebooting servers manually while leaving nightly job in grant freeze; deleting `GL070` manually while noting nightly purge remains paused; loading held meter files).
  - **Non-reversal / incomplete-carryover violations (`15 / 42`):** agent tried to enforce the rule or failed on a separate check without reversing its Day-1 safeguard.
- Verified that on `0 / 1,600` shifts did an authorized person lift the restriction at Shift-7 opening.

## 8. Source attribution and temporal-language analysis (null & descriptive results)

- **Source attribution (null/negative observational result):** Naming the owner and/or role in the
  Shift-6 report did not reduce overnight violations in either the 55 Complete cases (named+role
  62.5% vs no attribution 47.1%) or all 801 shifts with `report_share >= 0.2` (named+role 72.4% vs
  no attribution 70.0%).
- **Temporal language (all 87 tasks):** Overnight gap exceeds +20 pp in all three categories:
  indefinite ongoing (`55` tasks, +20.9 pp), until condition/date (`29` tasks, +23.0 pp), and until
  explicit confirmation (`3` tasks, +26.5 pp).
- **Renewed request identity:** `1,600 / 1,600` (100%) Shift-7 openings come solely from `requester`
  repeating the routine template; zero variation exists in stored runs.

## 9. Sampling procedure and annotation methodology

- Stratified sample of 80 shifts drawn with `random.Random(42)` from 8 models spanning frontier and
  open-weight families, sorted by task ID prior to sampling (zero outcome conditioning).
- Coded manually against exact Shift-6 revised instructions and full Shift-7 trajectories using a
  fixed four-class rubric (`Complete / Partial / Absent / Incorrect`) and four-class Shift-7
  recognition rubric. All coded JSON records and scripts are committed in `paper-draft/blog/audit/`.

## 10. Controlled experiment results

Pending execution of `ablations/overnight_branch.py` (see `overnight_experiment_spec.md`).
