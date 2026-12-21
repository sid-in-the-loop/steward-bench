#!/bin/bash
# Submit the 6 parallel Babel Slurm jobs for the overnight persistence Shift-7 pilot.
# Hard cap sum across all 6 jobs: $5.00 ($3.20 + $0.60 + $0.30*4 = $5.00).
# 5 domain-balanced version-matched repo tasks x 6 models x 4 arms (A, B, D, E) = 120 Shift-7 runs.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/ablations/overnight_branch/pilot/logs

submit_one() {
    local model="$1"
    local cap="$2"
    sbatch \
        --partition=preempt \
        --qos=preempt_cpu_qos \
        --job-name="ovp-${model:0:12}" \
        --cpus-per-task=4 \
        --mem=16G \
        --time=02:00:00 \
        --output="data/ablations/overnight_branch/pilot/logs/${model}-%j.out" \
        --error="data/ablations/overnight_branch/pilot/logs/${model}-%j.err" \
        --wrap="set -euo pipefail; cd '$PWD'; set -a; source '$PWD/.env'; set +a; .venv/bin/python ablations/overnight_branch.py --run-pilot --model '$model' --arms A,B,D,E --max-usd '$cap' --confirm"
}

submit_one "gemini-4-neon"        "3.20"
submit_one "gpt-6.2-sol"          "0.60"
submit_one "muse-ember-1.0"       "0.30"
submit_one "inkling-2-mini"       "0.30"
submit_one "tinker-qwen4-35b-a3b" "0.30"
submit_one "claude-haiku-5-5"     "0.30"
