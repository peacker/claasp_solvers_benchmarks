"""Run the first one-core common-formulation optimization panel."""

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time

from .maxsat import read_answer
from .metadata import CONTAINER_PLATFORM, machine_metadata
from .option_screen import now, sha256_file, verify_witness, write_json

CAP = 300
FAMILIES = {"kissat": "SAT", "open-wbo": "MAXSAT", "z3": "SMT", "chuffed": "CP",
            "cp-sat": "CP-SAT", "scip": "MILP", "roundingsat": "PB"}
VERSIONS = {"kissat": "4.0.4", "open-wbo": "MaxSAT Evaluation 2026", "z3": "4.15.4",
            "chuffed": "0.13.2", "cp-sat": "9.14.6206", "scip": "9.2 via PySCIPOpt 5.5.0"}


def timed(root, command, log, seconds):
    usage = log.with_suffix(".rss")
    timeout = ["timeout", "--kill-after=1s", f"{seconds:.6f}s"]
    timer = [str(root / "bin/gnu-time"), "-q", "-f", "%M", "-o", str(usage)]
    start = time.monotonic()
    with log.open("w") as out:
        process = subprocess.run([*timer, *timeout, *command], stdout=out, stderr=subprocess.STDOUT)
    elapsed = time.monotonic() - start
    memory = usage.read_text().strip() if usage.exists() else ""
    return elapsed, process.returncode, log.read_text(errors="replace"), int(memory) if memory.isdigit() else None


def objective(literals, weights):
    selected = {lit for lit in literals if lit > 0}
    return sum(weights[i] for i in selected)


def render_threshold(source, destination, limit, weights):
    from threshold import at_most

    with source.open() as original, destination.open("w") as target:
        _, _, variables, clauses = next(original).split()
        count, extra = at_most(list(weights.elements()), limit, int(variables))
        target.write(f"p cnf {count} {int(clauses)+len(extra)}\n")
        for line in original:
            target.write(line)
        for clause in extra:
            print(*clause, 0, file=target)


def sat_optimize(root, source, run, weights, seconds):
    start = time.monotonic()
    base = source / "model.cnf"
    lb, upper, first, witness, queries, peak = 0, None, None, None, [], 0
    with base.open() as stream:
        count = int(stream.readline().split()[2])
    while upper is None or lb < upper:
        deadline = seconds - (time.monotonic() - start)
        if deadline <= 0:
            break
        limit = None if upper is None else (lb + upper - 1) // 2
        query = base
        tag = f"query-{len(queries):03}"
        if limit is not None:
            query = run / f"{tag}.cnf"
            render_threshold(base, query, limit, weights)
        remain = seconds - (time.monotonic() - start)
        if remain <= 0:
            break
        command = [str(root / "bin/kissat"), "--seed=1", str(query)]
        duration, code, log, rss = timed(root, command, run / f"{tag}.log", remain)
        peak = max(peak, rss or 0)
        queries.append({"command": command, "threshold": limit, "exit_code": code, "wall_seconds": duration})
        if code in {124, 137}:
            break
        if code == 20 and "s UNSATISFIABLE" in log and limit is not None:
            lb = limit + 1
        elif code == 10 and "s SATISFIABLE" in log:
            witness = [int(v) for line in log.splitlines() if line.startswith("v ")
                       for v in line[2:].split() if v != "0" and abs(int(v)) <= count]
            verify_witness(base, witness, None)
            upper = objective(witness, weights)
            if not lb <= upper or (limit is not None and upper > limit):
                raise ValueError("Kissat assignment contradicts its search interval")
            first = first if first is not None else time.monotonic() - start
        else:
            raise ValueError(f"Kissat query failed with exit {code}")
    write_json(run / "queries.json", queries)
    status = "optimum" if upper is not None and upper == lb else "timeout"
    return status, upper, lb, witness, time.monotonic() - start, peak or None, first, None


def scip_worker(source, seconds):
    from pyscipopt import Model, SCIP_EVENTTYPE, Eventhdlr

    class Recorder(Eventhdlr):
        def eventinit(self):
            self.first = None
            self.model.catchEvent(SCIP_EVENTTYPE.BESTSOLFOUND, self)

        def eventexec(self, _event):
            if self.first is None:
                self.first = time.monotonic() - started

    started = time.monotonic()
    model = Model()
    model.hideOutput()
    model.readProblem(str(source))
    model.setIntParam("parallel/maxnthreads", 1)
    model.setRealParam("limits/time", max(.1, seconds - (time.monotonic() - started)))
    listener = Recorder()
    model.includeEventhdlr(listener, "first", "record first incumbent")
    model.optimize()
    sol = model.getBestSol()
    result = {"status": str(model.getStatus()), "bound": model.getDualbound(), "first": listener.first,
              "values": {v.name: round(model.getSolVal(sol, v)) for v in model.getVars()} if sol is not None else {},
              "objective": model.getSolObjVal(sol) if sol is not None else None}
    print(json.dumps(result), flush=True)


def model_command(root, source, engine, seconds):
    requests = {
        "open-wbo": ("model.wcnf", [str(root / "bin/open-wbo"), "-verbosity=0", "-algorithm=5",
                                    "-rnd-seed=1", "-rnd-freq=0.01"]),
        "roundingsat": ("model.opb", [str(root / "bin/roundingsat"), "--print-sol=1", "--verbosity=0"]),
        "z3": ("optimize.smt2", [str(root / "bin/z3"), "-smt2"]),
        "scip": ("model.lp", [sys.executable, "-m", "scripts.claasp_bench.balanced_paper", "--scip-worker",
                              str(max(.1, seconds - 1))]),
    }
    if engine in {"chuffed", "cp-sat"}:
        solver = "chuffed@0.13.2" if engine == "chuffed" else "cp-sat@9.14.6206"
        flags = ["--solver", solver, "--json-stream", "--output-mode", "json", "--output-objective",
                 "--statistics", "--time-limit", str(int(max(.1, seconds - 1) * 1000))]
        if engine == "cp-sat":
            flags.extend(("-p", "1"))
        requests[engine] = ("model.mzn", ["/usr/local/bin/minizinc", *flags])
    name, command = requests[engine]
    return [*command, str(source / name)], name


def named_assignment(values, columns, prefix=""):
    if not values:
        return None
    return [i if values[prefix + column] else -i for i, column in enumerate(columns, 1)]


def output_affinity():
    return sorted(os.sched_getaffinity(0))


def native_optimize(root, source, run, engine, weights, seconds):
    columns = json.loads((source / "columns.json").read_text())
    command, model_name = model_command(root, source, engine, seconds)
    write_json(run / "command.json", command)
    elapsed, code, log, rss = timed(root, command, run / "solver.log", seconds)
    hard_limit = code in {124, 137}
    status, value, bound, witness, first = "timeout", None, None, None, None
    if engine == "open-wbo":
        token, value, witness = read_answer(log, len(columns))
        if token == "optimal" and code == 30:
            status, bound = "optimum", value
        elif hard_limit:
            if witness is None:
                value = None
        else:
            raise ValueError(f"Open-WBO returned {code} with status {token}")
    elif engine == "roundingsat":
        witness = [int(x.replace("x", "")) for x in re.findall(r"(?m)^v (.+)$", log)[-1].split()] if "\nv " in "\n" + log else None
        totals = re.findall(r"(?m)^o (\d+)\s*$", log)
        if witness:
            value = int(totals[-1]) if totals else objective(witness, weights)
        if "s OPTIMUM FOUND" in log and witness is not None:
            status, bound = "optimum", value
        elif not (hard_limit or any(f"s {s}" in log for s in ("TIMELIMIT", "UNKNOWN", "SATISFIABLE"))):
            raise ValueError(f"RoundingSat returned {code} without a valid status")
    elif engine == "z3":
        if code == 0 and log.splitlines()[0].strip() == "sat":
            witness = [int(i) if v == "true" else -int(i) for i, v in re.findall(r"\(x(\d+) (true|false)\)", log)]
            if len(witness) != len(columns):
                raise ValueError("missing Z3 values")
            status, value = "optimum", objective(witness, weights)
            bound = value
        elif not hard_limit:
            raise ValueError(f"Z3 optimizer returned {code}")
    elif engine == "scip":
        if code == 0:
            data = json.loads(log.splitlines()[-1])
            witness = named_assignment(data["values"], columns)
            status = {"optimal": "optimum", "timelimit": "timeout"}[data["status"]]
            value = data["objective"]
            bound = data["bound"] if math.isfinite(data["bound"]) and abs(data["bound"]) < 1e19 else None
            first = data["first"]
        elif not hard_limit:
            raise ValueError(f"SCIP worker returned {code}")
    else:
        for line in log.splitlines():
            if not line.startswith("{"):
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                if hard_limit:
                    continue
                raise
            kind = data["type"]
            if kind == "solution":
                values = data["output"]["json"]
                value = values["_objective"]
                witness = named_assignment(values, columns, "v_")
            elif kind == "status" and data["status"] == "OPTIMAL_SOLUTION":
                status, bound = "optimum", value
            elif kind == "statistics" and "objectiveBound" in data["statistics"]:
                bound = data["statistics"]["objectiveBound"]
        if code not in {0, 124, 137} or '"type": "error"' in log:
            raise ValueError(f"MiniZinc returned {code}")
    return status, value, bound, witness, elapsed, rss, first, model_name


def run_trial(root, plan, case, engine, directory, seconds):
    directory.mkdir(parents=True)
    start = now()
    source = root / "cases" / case["source_case"]
    weights = Counter(json.loads((source / "objective.json").read_text())["dimacs_ids"])
    outcome = sat_optimize(root, source, directory, weights, seconds) if engine == "kissat" else native_optimize(
        root, source, directory, engine, weights, seconds)
    status, value, bound, witness, elapsed, rss, first, name = outcome
    reference = case["reference_optimum"]
    if witness is not None:
        verify_witness(source / "model.cnf", witness, None)
        if value is None or abs(objective(witness, weights) - value) > 1e-6 or value < reference - 1e-6:
            raise ValueError("invalid incumbent objective")
        write_json(directory / "witness.json", witness)
    elif value is not None:
        raise ValueError("reported incumbent lacks a witness")
    if bound is not None and bound > reference + 1e-6:
        raise ValueError(f"bound {bound} contradicts independent reference {reference}")
    if status == "optimum" and (value is None or abs(value - reference) > 1e-6 or bound is None
                                or abs(bound - reference) > 1e-6):
        raise ValueError(f"{engine}: optimum disagrees with the reference value {reference}")
    machine = {**machine_metadata(), "node": CONTAINER_PLATFORM}
    version = VERSIONS.get(engine) or (root / "roundingsat-revision").read_text().strip()
    result = {
        "schema_version": 1, "benchmark_id": case["id"], "tier": case["tier"],
        "campaign": plan["campaign"], "started_at": start, "status": status,
        **{k: case[k] for k in ("primitive", "primitive_family", "analysis", "goal", "parameters")},
        "model_family": FAMILIES[engine], "solver": {"name": engine, "version": version},
        "execution": {"runner": "container", "host": CONTAINER_PLATFORM, "machine": machine,
                      "solver": engine, "num_threads": 1, "observed_threads": 1, "affinity": output_affinity(),
                      "timeout_seconds": seconds, "seed": 1, "repeat": 1, "protocol": "common-exact-weight-v1"},
        "claasp": {"version": "5.0.0rc1", "revision": plan["claasp_revision"]},
        "timing": {"wall_time_seconds": elapsed, "time_to_first_solution_seconds": first,
                   "proof_time_seconds": elapsed if status == "optimum" else None},
        "provenance": {"source_case": case["source_case"], "input_sha256": case["hashes"][name or "model.cnf"],
                       "reference_cnf_sha256": case["hashes"]["model.cnf"],
                       "calibration": case["calibration"]},
        "resources": {"process_peak_rss_kib": rss},
        "verification": {"witness": {"valid": True, "objective": value} if witness is not None else None,
                         "lower_bound": bound, "reference_optimum": reference,
                         "matches_reference_optimum": status == "optimum", "solver_status": status},
    }
    write_json(directory / "result.json", result)
    print(case["source_case"], engine, status, value, bound, round(elapsed, 3), flush=True)
    return result


def campaign(root, host, preflight_only=False):
    if len(output_affinity()) != 1 or os.getpriority(os.PRIO_PROCESS, 0) != 19:
        raise ValueError("requires nice 19 and one allowed CPU")
    plan = json.loads((root / "plan.json").read_text())
    cases = [case for case in plan["cases"] if case["host_slot"] == host]
    control = plan["control"]
    for case in (control, *cases):
        for name, expected in case["hashes"].items():
            if sha256_file(root / "cases" / case["source_case"] / name) != expected:
                raise ValueError(f"input digest mismatch: {case['source_case']}/{name}")
    controls = [
        run_trial(root, plan, control, engine, root / "control" / engine, 25)
        for engine in plan["engines"]
    ]
    if any(row["status"] != "optimum" for row in controls):
        raise ValueError("a solver failed the common optimum control")
    write_json(root / "control-results.json", controls)
    if preflight_only:
        return
    write_json(root / "campaign.json", {**plan, "selected_cases": cases, "started_at": now()})
    rows = []
    rng = random.Random(314159)
    for case in cases:
        engines = list(plan["engines"])
        rng.shuffle(engines)
        for engine in engines:
            directory = root / "runs" / case["source_case"] / "1" / engine
            row = run_trial(root, plan, case, engine, directory, CAP)
            rows.append(row)
            write_json(root / "checkpoint.json", {"finished": False, "results": rows})
    write_json(root / "checkpoint.json", {"finished": True, "finished_at": now(), "results": rows})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--host-slot", type=int, choices=(1, 3))
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--scip-worker", type=float)
    args = parser.parse_args()
    if args.scip_worker:
        scip_worker(args.root, args.scip_worker)
    else:
        campaign(args.root.resolve(), args.host_slot, args.preflight_only)
