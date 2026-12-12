#!/usr/bin/env bash
# Run the first trail comparison serially, ordered by core budget and case priority.
set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "usage: $0 STAGED_ROOT EXISTING_SUITE_ROOT" >&2
    exit 2
fi
staged="$(realpath "$1")"
suite="$(realpath "$2")"
repo="$(cd "$(dirname "$0")/.." && pwd)"
output="$staged/runs"
tools="$staged/tools"
mkdir -p "$output" "$tools"
exec 9>"$output/campaign.lock"
flock -n 9

export PYTHONPATH="$repo:$staged/src:$suite:$suite/solvers/python:$suite/solvers/pilot-python"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1

python3 - "$suite" "$tools" <<'PY'
from pathlib import Path
import sys

suite, tools = map(Path, sys.argv[1:])
for name in ("portfolio.py", "scip_runner.py"):
    source = (suite / name).read_text()
    original = "choices=(1, 8, 32)"
    updated = "choices=(1, 4, 8, 32)"
    if source.count(original) == 1:
        source = source.replace(original, updated)
    elif updated not in source:
        raise SystemExit(f"Cannot verify core choices in {name}")
    if name == "portfolio.py":
        changes = {
            'choices=("kissat", "chuffed", "z3")': 'choices=("kissat", "chuffed", "z3", "open-wbo")',
            '|s SATISFIABLE|': '|s OPTIMUM FOUND|s SATISFIABLE|',
            '        if token in {"unsat",': '''        if engine == "open-wbo" and token == "s OPTIMUM FOUND":
            results.add("optimal")
        if token in {"unsat",''',
            ' if engine == "kissat" else {}': ''' if engine == "kissat" else (
        {"optimal": 30, "infeasible": 20} if engine == "open-wbo" else {}
    )''',
            'def engine_command(engine, source, seed, mode):': '''def engine_command(engine, source, seed, mode):
    if engine == "open-wbo":
        return [str(ROOT/"solvers/maxsat/bin/open-wbo-mse2026"), "-verbosity=0",
                f"-rnd-seed={seed}", "-rnd-freq=0.01", str(source)]''',
            '"chuffed": {".mzn", ".fzn"}}': '"chuffed": {".mzn", ".fzn"}, "open-wbo": {".wcnf"}}',
            'args.engine != "chuffed"': 'args.engine not in {"chuffed", "open-wbo"}',
            'if flat != source else None)': 'if args.engine == "chuffed" and flat != source else None)',
        }
        for previous, replacement in changes.items():
            if source.count(previous) != 1:
                raise SystemExit(f"Cannot verify Open-WBO adapter marker: {previous}")
            source = source.replace(previous, replacement)
    (tools / name).write_text(source)
solvers = tools / "solvers"
if not solvers.exists():
    solvers.symlink_to(suite / "solvers", target_is_directory=True)
PY
(cd "$tools" && sha256sum portfolio.py scip_runner.py > SHA256SUMS)

cd "$repo"
runner=(python3 -m scripts.claasp_bench.bare_metal benchmarks/trail-comparison-01
        --root "$staged" --output "$output" --tool-root "$tools")
"${runner[@]}" --dry-run
"${runner[@]}"
