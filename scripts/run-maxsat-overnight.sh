#!/usr/bin/env bash
# Keep this one-core campaign on a CPU outside the multicore follow-up masks.
set -euo pipefail
cd "$(dirname "$0")/.."

staged=$(realpath "${1:?usage: run-maxsat-overnight.sh STAGED_ROOT OUTPUT_ROOT CPU}")
destination=$(realpath -m "${2:?specify the output root}")
cpu=${3:?specify a physical CPU on the other socket}
mkdir -p "$destination"
exec 9>"$destination/lock"
flock -n 9

export EPYC2_STAGED_ROOT="$staged"
export PYTHONPATH="$PWD:$staged:$staged/solvers/python:$staged/solvers/pilot-python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1

deadline="$(($(date +%s)+28800))"
run() {
    python3 -m claasp_bench.epyc2 "$1" --root "$staged" --output "$2" \
        --single-cpu "$cpu" --stop-by "$deadline" --repeat "$3"
}
run benchmarks/maxsat-primary "$destination/primary" 1
date -Is > "$destination/PRIMARY_FINISHED"
run benchmarks/maxsat-overnight "$destination/extension" 1
date -Is > "$destination/EXTENSION_FINISHED"
run benchmarks/maxsat-primary "$destination/primary" 3
run benchmarks/maxsat-overnight "$destination/extension" 3
date -Is > "$destination/QUEUE_STOPPED"
