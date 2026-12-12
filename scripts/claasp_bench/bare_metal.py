"""Run pinned, staged CLAASP models with the native AMD EPYC 7763 bare metal solver tools."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

from .maxsat import COMMANDS
from .metadata import BARE_METAL_RUNNER, annotate_bare_metal, machine_metadata
from .peak_memory import collect_peak_memory
from .solver_config import native_gurobi, parse_solver_configurations
from .upstream_solver_io import maxsat_command, read_maxsat_answer, write_wcnf


VERSIONS = {
    "innovium": "79dbb08", "gurobi": "11.0.0", "scip": "9.2.3",
    "kissat": "4.0.4", "chuffed": "0.13.2", "z3": "4.15.4",
    "cp-sat": "9.14.6206", "rc2": "PySAT 1.8.dev24 / Glucose 3",
    **{engine: "MaxSAT Evaluation 2026" for engine in COMMANDS},
}
FAMILIES = {
    "innovium": "milp", "gurobi": "milp", "scip": "milp", "kissat": "sat",
    "chuffed": "cp", "z3": "smt", "cp-sat": "cp", "rc2": "maxsat",
    **dict.fromkeys(COMMANDS, "maxsat"),
}
STATUS = {
    "optimal": "optimum", "feasible": "sat", "infeasible": "unsat",
    "time_limit": "timeout", "timelimit": "timeout", "unknown": "unknown",
}


def read_lp(path):
    from pyscipopt import Model

    model = Model()
    model.hideOutput()
    model.readProblem(str(path))
    return model


def prepare_threshold(source, target, limit, render):
    target.mkdir(exist_ok=True)
    weights = json.loads((source / "objective.json").read_text())["variables"]
    lp = (source / "model.lp").read_text()
    _, constraints = lp.split("\nSubject To\n", 1)
    expression = " + ".join(weights)
    (target / "model.lp").write_text(
        f"Minimize\n objective: 0 {weights[0]}\nSubject To\n pilot_limit: "
        f"{expression} <= {limit}\n{constraints}"
    )
    for suffix in ("cnf", "mzn", "smt2"):
        render(source / f"model.{suffix}", target / f"model.{suffix}", limit)


def solve_rc2(source):
    from pysat.examples.rc2 import RC2
    from pysat.formula import CNF, WCNF

    formula = WCNF()
    formula.extend(CNF(from_file=str(source / "model.cnf")).clauses)
    weights = json.loads((source / "objective.json").read_text())["dimacs_ids"]
    formula.extend([[-bit] for bit in weights], weights=[1] * len(weights))
    with RC2(formula, solver="g3") as solver:
        model = solver.compute()
        print(json.dumps({"model": model, "cost": solver.cost}))


def rc2_trial(source, folder, model, seconds, cpu):
    from native_smoke import TIME

    command = ["taskset", "-c", str(cpu), "/usr/bin/time", "-o",
               str(folder / "resource.txt"), "-f", TIME, sys.executable,
               "-m", "scripts.claasp_bench.bare_metal", "--rc2-worker", str(source)]
    start = time.monotonic()
    with (folder / "solver.log").open("w") as log:
        proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return {"status": "time_limit", "wall_seconds": time.monotonic() - start,
                    "workers_observed": 1, "command": command}
    wall = time.monotonic() - start
    if proc.returncode:
        raise RuntimeError(f"RC2 failed, see {folder / 'solver.log'}")
    answer = json.loads((folder / "solver.log").read_text())
    if answer["model"] is None:
        return {"status": "infeasible", "wall_seconds": wall, "command": command, "workers_observed": 1}
    witness = check_maxsat(source, folder, model, answer["model"], answer["cost"])
    return {"status": "optimal", "witness": witness, "wall_seconds": wall,
            "final_lower_bound": answer["cost"], "workers_observed": 1, "command": command}


def check_maxsat(source, folder, model, literals, cost):
    import run_remaining

    names = run_remaining.MZN_BOOL.findall((source / "model.mzn").read_text())
    if not names:
        names = run_remaining.MZN_INT.findall((source / "model.mzn").read_text())
    if len(names) != model.getNVars():
        raise ValueError("DIMACS column mapping does not match the original model")
    values = {names[abs(lit) - 1]: int(lit > 0) for lit in literals if abs(lit) <= len(names)}
    witness = run_remaining.checked(model, folder, values)
    if not witness["valid"] or witness["objective"] != cost:
        raise ValueError("MaxSAT objective or witness failed source-model verification")
    return witness


def external_maxsat_trial(engine, source, folder, model, seconds, binary_dir, cpu):
    from native_smoke import TIME

    executable, *options = COMMANDS[engine]
    binary = binary_dir / executable
    weights = json.loads((source / "objective.json").read_text())["dimacs_ids"]
    problem = folder / "model.wcnf"
    variables = write_wcnf(source / "model.cnf", weights, problem)
    command = ["taskset", "-c", str(cpu), "/usr/bin/time", "-o", str(folder / "resource.txt"),
               "-f", TIME, *maxsat_command(binary, problem, options=options)]
    start = time.monotonic()
    log_path = folder / "solver.log"
    timed_out = False
    with log_path.open("w") as log:
        with subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                              start_new_session=True) as proc:
            try:
                proc.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
    wall = time.monotonic() - start
    result = {"status": "time_limit", "wall_seconds": wall, "workers_observed": 1,
              "command": command, "input_sha256": sha256(problem.read_bytes()).hexdigest(),
              "solver_sha256": sha256(binary.read_bytes()).hexdigest()}
    if timed_out:
        return result
    status, cost, literals = read_maxsat_answer(log_path.read_text(errors="replace"), variables, returncode=proc.returncode)
    result["status"] = status
    if proc.returncode not in {0, 10, 20, 30} or status == "unknown":
        raise RuntimeError(f"{engine} returned exit {proc.returncode}, see {log_path}")
    if literals is not None:
        result["witness"] = check_maxsat(source, folder, model, literals, cost)
    if status == "optimal":
        result["final_lower_bound"] = cost
    return result


def open_wbo_portfolio(source, folder, model, seconds, cores, seed):
    from run_remaining import base

    executable, *options = COMMANDS["open-wbo"]
    problem = folder / "model.wcnf"
    weights = json.loads((source / "objective.json").read_text())["dimacs_ids"]
    variables = write_wcnf(source / "model.cnf", weights, problem)
    report, logs = base.portfolio("open-wbo", problem, folder, cores, seed, seconds, "optimize")
    if len(report["workers"]) != cores:
        raise ValueError("Open-WBO portfolio did not launch the requested workers")
    status = {"deadline": "time_limit", "deadline_before_barrier": "time_limit",
              "all_workers_exited": "unknown"}.get(report["reason"], report["reason"])
    result = {
        "status": status,
        "wall_seconds": report.get("decision_seconds") or report["elapsed_seconds_including_cleanup"],
        "workers_observed": len(report["workers"]),
        "input_sha256": sha256(problem.read_bytes()).hexdigest(),
        "solver_sha256": sha256((base.ROOT / "solvers" / "maxsat" / "bin" / executable).read_bytes()).hexdigest(),
        "solver_options": [*options, "-rnd-freq=0.01", f"worker seeds {seed}–{seed + cores - 1}"],
    }
    if status == "optimal":
        winner = next(worker for worker in report["workers"] if worker["cpu"] == report["winner_cpu"])
        answer, cost, literals = read_maxsat_answer((logs / winner["log"]).read_text(), variables)
        if answer != "optimal" or literals is None:
            raise ValueError("Open-WBO portfolio winner lacks a complete optimum")
        result["witness"] = check_maxsat(source, folder, model, literals, cost)
        result["final_lower_bound"] = cost
    return result


def trial(benchmark, engine, root, output, revision, repeat, cpu=0, configuration=None):
    import run_remaining
    from native_smoke import witness as check_lp_witness

    execution = benchmark.execution
    cores = execution.num_threads
    task = execution.task
    label = f"{engine}-{configuration.name}" if configuration else engine
    name = f"{label}-{cores:02d}c-r{repeat}"
    folder = output / benchmark.id / name
    record_file = folder / "result.json"
    if record_file.exists():
        previous = json.loads(record_file.read_text())
        prior = previous["execution"]
        if (previous["status"] != "error" and previous["claasp"]["revision"] == revision
                and prior["affinity"] == list(range(cpu, cpu + cores))
                and prior["timeout_seconds"] == execution.timeout_seconds
                and prior.get("solver_configuration") == (configuration.name if configuration else None)
                and previous.get("solver_output", {}).get("solver_parameters", {}) ==
                (configuration.options if configuration else {})):
            memory = collect_peak_memory(folder, engine, cores)
            if memory:
                previous["resources"] = {**(previous.get("resources") or {}), **memory}
            return annotate_bare_metal(previous)
    if folder.exists():
        folder.rename(folder.with_name(f"{name}.previous-{time.time_ns()}"))
    folder.mkdir(parents=True)
    source = root / "claasp" / task["source_case"]
    staged_lp = source / "model.lp"
    original = read_lp(staged_lp)
    feasibility = benchmark.goal == "decide_weight_threshold"
    limit = task.get("weight_limit")
    generated = feasibility and (source / "objective.json").exists()
    inputs = folder / "inputs" if generated else source
    preparation_start = time.monotonic()
    if generated:
        prepare_threshold(source, inputs, limit, run_remaining.render)
    elif feasibility and int(source.name.rsplit("-w", 1)[-1]) != limit:
        raise ValueError("staged threshold differs from the manifest")
    model = read_lp(inputs / "model.lp") if generated else original
    setup_seconds = time.monotonic() - preparation_start
    seconds = execution.timeout_seconds
    seed = (execution.seed or 1) + repeat - 1
    if engine in {"z3", "chuffed", "kissat", "open-wbo"}:
        seed = (execution.seed or 1) + 32 * (repeat - 1)
    started_at = datetime.now(timezone.utc).isoformat()
    outer_start = time.monotonic()
    try:
        if engine == "rc2":
            run = rc2_trial(source, folder, original, seconds, cpu)
        elif engine == "open-wbo" and benchmark.campaign == "trail_comparison_01":
            run = open_wbo_portfolio(source, folder, original, seconds, cores, seed)
        elif engine in COMMANDS:
            run = external_maxsat_trial(engine, source, folder, original, seconds,
                                        root / "solvers" / "maxsat" / "bin", cpu)
        elif configuration:
            from types import SimpleNamespace

            args = SimpleNamespace(cores=cores, seed=seed, seconds=seconds, cpu_start=cpu)
            run = native_gurobi(inputs / "model.lp", folder, model, args, configuration)
            if feasibility:
                run["final_lower_bound"] = None
        elif cpu:
            from types import SimpleNamespace
            from native_smoke import run as run_native

            run = run_native(engine, staged_lp, folder, original,
                             SimpleNamespace(cores=1, seed=seed, seconds=seconds, cpu_start=cpu))
            if run.get("cpu_affinity") != [cpu]:
                raise RuntimeError("native launcher did not honor the requested CPU")
        else:
            run = run_remaining.discrete(engine, folder, cores, seed, seconds, model, inputs, feasibility)
        witness = run.get("witness")
        if generated and witness:
            path = folder / engine / "result.sol"
            if not path.is_file():
                path = folder / "checked.sol"
            witness = check_lp_witness(original, path)
            if not witness or not witness["valid"] or witness["objective"] > limit:
                raise ValueError("threshold witness failed source-model verification")
            run["witness"] = witness
        if feasibility and witness and witness["valid"]:
            run["status"] = "feasible"
    except (AssertionError, OSError, ValueError, RuntimeError, KeyError, StopIteration,
            subprocess.TimeoutExpired) as exc:
        run = {"status": "runner_error", "error": f"{type(exc).__name__}: {exc}"}
    outer_seconds = time.monotonic() - outer_start
    actual = run.get("workers_observed")
    if engine == "gurobi":
        log = folder / engine / "stdout.log"
        if log.exists():
            match = re.search(r"Thread count was (\d+)", log.read_text(errors="replace"))
            if match:
                actual = int(match[1])
    status = STATUS.get(run["status"], "error")
    semantic_seconds = None
    if benchmark.campaign in {"linear_calibration", "trail_comparison_01"} and (run.get("witness") or {}).get("valid"):
        from .linear_calibration import verify_trial

        semantic_start = time.monotonic()
        try:
            run["witness"] = verify_trial(benchmark.parameters, folder, engine, run["witness"], benchmark.analysis)
            if status == "optimum" and (
                run.get("final_lower_bound") is None
                or abs(run["witness"]["objective"] - run["final_lower_bound"]) > 1e-6
            ):
                raise ValueError("reported optimum has no matching lower bound")
        except (ArithmeticError, AssertionError, KeyError, OSError, ValueError) as exc:
            run["witness"]["valid"] = False
            status = "error"
            run["error"] = f"CLAASP replay failed: {type(exc).__name__}: {exc}"
        semantic_seconds = time.monotonic() - semantic_start
    if status in {"sat", "optimum"} and not (run.get("witness") or {}).get("valid"):
        status = "error"
    expected = execution.expected_status
    if expected and status in {"sat", "unsat", "optimum"} and status != expected:
        status = "error"
        run["error"] = f"Expected {expected}, got {run['status']}"
    suffix = {"kissat": "cnf", "rc2": "cnf", "z3": "smt2", "chuffed": "mzn", "cp-sat": "mzn"}.get(engine, "lp")
    first = run.get("first_incumbent_observed_wall_seconds")
    if feasibility and status == "sat" and first is None:
        first = run.get("wall_seconds")
    proof_time = run.get("wall_seconds") if status in {"optimum", "unsat"} else None
    result = {
        "schema_version": 1, "benchmark_id": benchmark.id, "tier": benchmark.tier,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "started_at": started_at,
        "campaign": benchmark.campaign or benchmark.tier,
        "primitive": benchmark.primitive, "primitive_family": benchmark.primitive_family,
        "analysis": benchmark.analysis, "goal": benchmark.goal, "model_family": FAMILIES[engine].upper(),
        "parameters": benchmark.parameters, "status": status,
        "execution": {"runner": BARE_METAL_RUNNER, "host": socket.gethostname(), "solver": engine,
                      "machine": machine_metadata(),
                      "seed": seed, "repeat": repeat, "num_threads": cores,
                      "observed_threads": actual, "timeout_seconds": seconds,
                      "affinity": list(range(cpu, cpu + cores))},
        "claasp": {"version": "5.0.0rc1", "revision": revision},
        "cipher": {"parameters": benchmark.parameters},
        "resources": {"peak_memory_mb": None, **collect_peak_memory(folder, engine, cores)},
        "solver_output": {"solver_version": VERSIONS[engine],
                          "solver_sha256": run.get("solver_sha256"),
                          "solver_options": run.get("solver_options",
                              list(COMMANDS[engine][1:]) if engine in COMMANDS else None)},
        "error": run.get("error"),
        "solver": {"name": engine, "version": VERSIONS[engine]},
        "timing": {"wall_time_seconds": run.get("wall_seconds"),
                   "solve_time_seconds": run.get("solver_seconds"),
                   "build_time_seconds": setup_seconds, "outer_wall_seconds": outer_seconds,
                   "time_to_first_solution_seconds": first, "proof_time_seconds": proof_time},
        "provenance": {"source_case": task["source_case"], "source_lp_sha256": sha256(staged_lp.read_bytes()).hexdigest(),
                       "input_sha256": run.get("input_sha256") or sha256((inputs / f"model.{suffix}").read_bytes()).hexdigest()},
        "verification": {"witness": run.get("witness"), "lower_bound": run.get("final_lower_bound"),
                         "solver_status": run["status"], "error": run.get("error")},
    }
    if configuration:
        result["execution"]["solver_configuration"] = configuration.name
        result["solver_output"]["solver_parameters"] = configuration.options
    if semantic_seconds is not None:
        result["verification"]["semantic_replay_seconds"] = semantic_seconds
    annotate_bare_metal(result)
    temp = record_file.with_suffix(".tmp")
    temp.write_text(json.dumps(result, indent=2) + "\n")
    temp.replace(record_file)
    return result


def refresh_records(records, output, summarize, write_json):
    with (output / "results.tmp").open("w") as handle:
        for record in records:
            handle.write(json.dumps(record, allow_nan=False) + "\n")
    (output / "results.tmp").replace(output / "results.jsonl")
    write_json(output / "summary.json", summarize(records))


def main():
    from .loader import load_benchmarks
    from .results import summarize, write_json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", type=Path, nargs="?")
    parser.add_argument("--root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--revision-file", type=Path, default=Path("CLAASP_REVISION"))
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--single-cpu", type=int, default=0)
    parser.add_argument("--tool-root", type=Path, help="directory with the staged portfolio and SCIP launchers")
    parser.add_argument("--stop-by", type=int, help="Unix timestamp after which no new trial may start")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--rc2-worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.rc2_worker:
        solve_rc2(args.rc2_worker)
        return
    if not (args.manifests and args.root and args.output and args.repeat > 0):
        parser.error("specify manifests, --root, --output, and a positive --repeat")
    root = args.root.resolve()
    output = args.output.resolve()
    revision = args.revision_file.read_text().strip()
    prior = json.loads((root / "run-plan.json").read_text())["sources"]["claasp_v5_commit"]
    if not revision.startswith(prior):
        parser.error("staged CLAASP revision differs from the harness pin")
    cases = sorted(load_benchmarks(args.manifests), key=lambda case: case.id)
    if not cases or len({case.id for case in cases}) != len(cases):
        parser.error("expected a nonempty manifest set with unique IDs")
    checksums = {}
    for line in (root / "MODEL-SHA256SUMS").read_text().splitlines():
        checksum, name = line.split(maxsplit=1)
        checksums[name] = checksum
    validated = set()
    for case in cases:
        ex = case.execution
        if args.single_cpu and (ex.num_threads != 1 or case.goal == "decide_weight_threshold" or
                                not set(ex.task["engines"]) <= {*COMMANDS, "rc2", "innovium", "gurobi"}):
            parser.error("alternate affinity requires one-core MaxSAT or native MILP optimization")
        source = (root / "claasp" / ex.task["source_case"]).resolve(strict=True)
        if (ex.runner != BARE_METAL_RUNNER or ex.num_threads not in {1, 4, 8, 32} or
                case.goal not in {"decide_weight_threshold", "minimize_trail_weight", "minimize_active_sboxes"} or
                not source.is_relative_to(root / "claasp") or
                not set(ex.task["engines"]) <= VERSIONS.keys() or
                not set(range(args.single_cpu, args.single_cpu + ex.num_threads)) <= os.sched_getaffinity(0)):
            parser.error(f"invalid bare-metal settings for {case.id}")
        if ex.num_threads > 8 and "gurobi" in ex.task["engines"]:
            parser.error("The bare-metal Gurobi license caps optimization at eight threads")
        maxsat_engines = {engine for engine in ex.task["engines"] if FAMILIES[engine] == "maxsat"}
        if maxsat_engines:
            portfolio = maxsat_engines == {"open-wbo"} and case.campaign == "trail_comparison_01"
            if case.goal == "decide_weight_threshold" or (ex.num_threads != 1 and not portfolio):
                parser.error("Only the Open-WBO portfolio supports multicore MaxSAT optimization")
            if portfolio and not args.tool_root:
                parser.error("Open-WBO portfolio runs require --tool-root")
        for engine in maxsat_engines.intersection(COMMANDS):
            binary = root / "solvers" / "maxsat" / "bin" / COMMANDS[engine][0]
            if not os.access(binary, os.X_OK):
                parser.error(f"missing executable {binary}")
        if source not in validated:
            for path in sorted(source.glob("model.*")) + sorted(source.glob("objective.json")):
                if checksums.get(str(path.relative_to(root))) != sha256(path.read_bytes()).hexdigest():
                    parser.error(f"staged checksum mismatch for {path}")
            validated.add(source)
        print(f"{case.id}: {', '.join(ex.task['engines'])}", flush=True)
    if args.dry_run:
        return
    if args.tool_root:
        import run_remaining

        run_remaining.base.ROOT = args.tool_root.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=True)
    records = []
    for case in cases:
        task = case.execution.task
        configurations = parse_solver_configurations(task.get("solver_configurations", {}), task["engines"])
        for repeat in range(1, args.repeat + 1):
            for engine in task["engines"]:
                for configuration in configurations.get(engine, (None,)):
                    if args.stop_by and time.time() + case.execution.timeout_seconds + 20 >= args.stop_by:
                        print("Overnight deadline would leave less than a full trial budget.", flush=True)
                        return
                    record = trial(case, engine, root, output, revision, repeat, args.single_cpu, configuration)
                    records.append(record)
                    refresh_records(records, output, summarize, write_json)
                    label = configuration.name if configuration else "default"
                    print(case.id, engine, label, record["status"], record["timing"]["wall_time_seconds"], flush=True)


if __name__ == "__main__":
    main()
