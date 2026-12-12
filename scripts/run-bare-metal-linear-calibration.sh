#!/usr/bin/env bash
# Run calibration serially after the MIPLIB campaign reaches its completion condition.
set -euo pipefail

if [[ $# -ne 3 ]]; then
    echo "usage: $0 STAGED_ROOT EXISTING_SUITE_ROOT MIPLIB_PROGRESS_JSON" >&2
    exit 2
fi
staged="$(realpath "$1")"
suite="$(realpath "$2")"
progress="$(realpath "$3")"
repo="$(cd "$(dirname "$0")/.." && pwd)"
output="$staged/runs"
mkdir -p "$output"
exec 9>"$output/campaign.lock"
flock -n 9

export PYTHONPATH="$repo:$staged/src:$suite:$suite/solvers/python:$suite/solvers/pilot-python"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1

python3 - "$progress" <<'PY'
import json
from pathlib import Path
import sys

progress = json.loads(Path(sys.argv[1]).read_text())
if (progress["state"], progress["completed"], progress["total"]) != ("finished", 240, 240):
    raise SystemExit("MIPLIB-240 has not finished")
PY

cd "$repo"
python3 -m scripts.claasp_bench.bare_metal benchmarks/linear-calibration --root "$staged" --output "$output" --dry-run
python3 -m scripts.claasp_bench.bare_metal benchmarks/linear-calibration --root "$staged" --output "$output"
