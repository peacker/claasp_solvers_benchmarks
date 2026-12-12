#!/usr/bin/env bash
# Hold the current batch's lock before doing any solver work.
set -euo pipefail
if [[ $# -ne 3 ]]; then
    echo "usage: $0 BENCHMARK_ROOT CURRENT_BATCH OUTPUT" >&2
    exit 2
fi
base="$(realpath "$1")"
batch="$(realpath "$2")"
output="$(realpath -m "$3")"
repo="$(cd "$(dirname "$0")/.." && pwd)"
suite="$base/suite-v1"
mkdir -p "$output"

exec 9>"$output/sweep.lock"
flock -n 9
test -e "$batch/runs/campaign.lock"
printf 'Waiting for the current campaign lock at %s\n' "$(date -u -Is)"
exec 8<"$batch/runs/campaign.lock"
while true; do
    flock 8
    if test -s "$batch/runs/results.jsonl" && test "$(wc -l < "$batch/runs/results.jsonl")" -eq 270; then
        break
    fi
    flock -u 8
    printf 'Waiting for all 270 current trials at %s\n' "$(date -u -Is)"
    sleep 60
done
printf 'Current campaign completed at %s\n' "$(date -u -Is)"

export PYTHONPATH="$repo:$batch/src:$suite:$suite/solvers/python:$suite/solvers/pilot-python"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
python3 -m scripts.claasp_bench.gurobi_sweep "$base" "$repo/results/verified" "$batch" "$output" --qualify-parallel
