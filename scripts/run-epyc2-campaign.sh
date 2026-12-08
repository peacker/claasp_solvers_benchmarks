#!/usr/bin/env bash
# Run the pilot and its calibration follow-up serially on EPYC2.
set -euo pipefail

cd "$(dirname "$0")/.."
harness="$PWD"
staged=$(realpath "${1:?usage: run-epyc2-campaign.sh STAGED_ROOT OUTPUT_ROOT}")
destination=$(realpath -m "${2:?specify the output root}")
mkdir -p "$destination/pilot" "$destination/followup"
exec 9>"$destination/campaign.lock"
flock -n 9

export PYTHONPATH="$harness:$staged:$staged/solvers/python:$staged/solvers/pilot-python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1

python3 -m claasp_bench.epyc2 benchmarks/pilot --root "$staged" --output "$destination/pilot"
printf '%s\n' "$(date -Is)" > "$destination/PILOT_FINISHED"

python3 -m claasp_bench.epyc2_followup benchmarks/pilot \
    "$destination/pilot/results.jsonl" "$destination/followup-manifests"
python3 -m claasp_bench.epyc2 "$destination/followup-manifests" --root "$staged" \
    --output "$destination/followup" --repeat 3
printf '%s\n' "$(date -Is)" > "$destination/FOLLOWUP_FINISHED"
