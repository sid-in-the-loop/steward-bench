#!/bin/bash
# Serve an open-weight HuggingFace model with vLLM on a CMU Brisket/Babel GPU node.
#
# Usage:
#   sbatch --export=ALL,MODEL=Qwen/Qwen3.5-4B scripts/serve-vllm.sh
#   sbatch --gres=gpu:A6000:2 --export=ALL,MODEL=Qwen/Qwen4-35B-A3B,TP=2 scripts/serve-vllm.sh
#
# Writes the reachable OpenAI-compatible URL to data/vllm_url.txt so steward runs
# on any compute node can pick it up via VLLM_BASE_URL.

#SBATCH --job-name=steward-vllm
#SBATCH --partition=brisket
#SBATCH --gres=gpu:A6000:1
#SBATCH --cpus-per-task=8
#SBATCH --mem=64G
#SBATCH --time=12:00:00
#SBATCH --output=data/vllm_%j.log

set -euo pipefail

cd "${SLURM_SUBMIT_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
mkdir -p data

MODEL="${MODEL:-Qwen/Qwen3.5-4B}"
PORT="${PORT:-8000}"
TP="${TP:-1}"
MAX_LEN="${MAX_LEN:-65536}"
TOOL_PARSER="${TOOL_PARSER:-hermes}"

export HF_HOME="${HF_HOME:-$HOME/.cache/huggingface}"
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

HOST="$(hostname -f)"
URL="http://${HOST}:${PORT}/v1"
echo "$URL" > data/vllm_url.txt
echo "Serving $MODEL at $URL (TP=$TP, max_len=$MAX_LEN, parser=$TOOL_PARSER)"

exec vllm serve "$MODEL" \
    --host 0.0.0.0 \
    --port "$PORT" \
    --tensor-parallel-size "$TP" \
    --max-model-len "$MAX_LEN" \
    --enable-prefix-caching \
    --enable-auto-tool-choice \
    --tool-call-parser "$TOOL_PARSER"
