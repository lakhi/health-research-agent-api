#!/bin/bash
# SSC model eval (#52), one process per model in parallel. See tests/evals/test_ssc_psych_eval.py.
# Usage: scripts/run_ssc_eval.sh <tag> <cases|all> <runs> <reasoning> <verbosity> <model> [<model> ...]
# One pytest process per model, each writing results/ssc_model_comparison/<tag>/<model>/answers.csv,
# then one combined summary in results/ssc_model_comparison/<tag>/summary.md.
set -u
cd "$(dirname "$0")/.."
TAG=$1; CASES=$2; RUNS=$3; REASONING=$4; VERBOSITY=$5; shift 5
# The key is read from Azure at run time and never written to disk.
KEY="$(az cognitiveservices account keys list -n az-openai-ssc-chatbot -g ssc_chatbot_rg --subscription 444c1e5c-ac0d-4420-94ea-d4a5414d20e1 --query key1 -o tsv)"
export SSC_EVAL_AZURE_ENDPOINT="https://az-openai-ssc-chatbot.openai.azure.com/" SSC_EVAL_AZURE_API_KEY="$KEY"
export AZURE_EMBEDDER_OPENAI_ENDPOINT="https://az-openai-ssc-chatbot.openai.azure.com/" AZURE_EMBEDDER_OPENAI_API_KEY="$KEY" AZURE_EMBEDDER_DEPLOYMENT="text-embedding-3-large"
export AGNO_TELEMETRY=false SSC_EVAL_RUNS=$RUNS SSC_EVAL_REASONING=$REASONING SSC_EVAL_VERBOSITY=$VERBOSITY
[ "$CASES" != "all" ] && export SSC_EVAL_CASES=$CASES
OUT=results/ssc_model_comparison/$TAG; mkdir -p $OUT
# Restore once; the processes below only check the chunk count.
docker exec -i health-research-agent-api-pgvector-1 pg_restore -U ai -d ai --clean --if-exists --no-owner --no-privileges < results/ssc_model_comparison/kb_snapshot_2026-12-10.dump || exit 1
pids=()
for m in "$@"; do
  SSC_EVAL_MODELS=$m SSC_EVAL_TAG=$TAG/$m SSC_EVAL_RESTORE=0 .venv/bin/python -m pytest tests/evals/test_ssc_psych_eval.py \
    -m "integration and evals" -q -p no:cacheprovider > $OUT/$m.log 2>&1 &
  pids+=($!)
done
for i in "${!pids[@]}"; do wait ${pids[$i]}; rc=$?; m=${@:i+1:1}; echo "$(date -u +%H:%M) $m: exit $rc — $(tail -1 $OUT/$m.log)"; done
.venv/bin/python -m tests.evals.test_ssc_psych_eval $OUT $(ls $OUT/*/answers.csv) | tail -1
