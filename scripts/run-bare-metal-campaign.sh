#!/usr/bin/env bash
# Run the pilot and its calibration follow-up serially on AMD EPYC 7763 bare metal.
set -euo pipefail

cd "$(dirname "$0")/.."
harness="$PWD"
staged=$(realpath "${1:?usage: run-bare-metal-campaign.sh STAGED_ROOT OUTPUT_ROOT}")
destination=$(realpath -m "${2:?specify the output root}")
mkdir -p "$destination/pilot" "$destination/followup"
exec 9>"$destination/campaign.lock"
flock -n 9

export PYTHONPATH="$harness:$staged:$staged/solvers/python:$staged/solvers/pilot-python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1

python3 -m scripts.claasp_bench.bare_metal benchmarks/pilot --root "$staged" --output "$destination/pilot"
python3 -m scripts.claasp_bench report "$destination/pilot/results.jsonl" --output "$destination/pilot-report.md"
python3 -m scripts.claasp_bench site "$destination/pilot/results.jsonl" --output "$destination/pilot-dashboard"
printf '%s\n' "$(date -Is)" > "$destination/PILOT_FINISHED"

python3 -m scripts.claasp_bench.bare_metal_followup benchmarks/pilot \
    "$destination/pilot/results.jsonl" "$destination/followup-manifests"
python3 -m scripts.claasp_bench.bare_metal "$destination/followup-manifests" --root "$staged" \
    --output "$destination/followup" --repeat 3
python3 -m scripts.claasp_bench report "$destination/followup/results.jsonl" --output "$destination/followup-report.md"
python3 -m scripts.claasp_bench site "$destination/followup/results.jsonl" --output "$destination/followup-dashboard"
printf '%s\n' "$(date -Is)" > "$destination/FOLLOWUP_FINISHED"
