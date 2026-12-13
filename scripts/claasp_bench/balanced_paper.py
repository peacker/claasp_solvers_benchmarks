"""Export and measure the common-formulation weight optimization routes."""

import argparse
from collections import Counter
from dataclasses import replace
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .linear_calibration import export_case, speck_suite_models, verify_lowering
from .native_inputs import at_most
from .metadata import CONTAINER_PLATFORM, machine_metadata
from .option_screen import now, sha256_file, verify_witness, write_json
from .upstream_solver_io import kissat_command, maxsat_command, read_kissat_answer, read_maxsat_answer, write_wcnf

FAMILIES = {"kissat": "SAT", "open-wbo": "MAXSAT", "z3": "SMT", "chuffed": "CP",
            "cp-sat": "CP-SAT", "scip": "MILP", "roundingsat": "PB"}
VERSIONS = {"kissat": "4.0.4", "open-wbo": "MaxSAT Evaluation 2026", "z3": "4.15.4",
            "chuffed": "0.13.2", "cp-sat": "9.14.6206", "scip": "9.2 via PySCIPOpt 5.5.0"}


def timed(binaries, command, log, seconds):
    usage = log.with_suffix(".rss")
    timeout = ["timeout", "--kill-after=1s", f"{seconds:.6f}s"]
    timer = [str(binaries / "gnu-time"), "-q", "-f", "%M", "-o", str(usage)]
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
    with source.open() as original, destination.open("w") as target:
        _, _, variables, clauses = next(original).split()
        count, extra = at_most(list(weights.elements()), limit, int(variables))
        target.write(f"p cnf {count} {int(clauses)+len(extra)}\n")
        for line in original:
            target.write(line)
        for clause in extra:
            print(*clause, 0, file=target)


def sat_optimize(binaries, source, run, weights, seconds):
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
        command = kissat_command(binaries / "kissat", query, seed=1)
        duration, code, log, rss = timed(binaries, command, run / f"{tag}.log", remain)
        peak = max(peak, rss or 0)
        queries.append({"command": command, "threshold": limit, "exit_code": code, "wall_seconds": duration})
        if code in {124, 137}:
            break
        answer, literals = read_kissat_answer(log, code)
        if answer == "unsat" and limit is not None:
            lb = limit + 1
        elif answer == "sat":
            witness = [literal for literal in literals if abs(literal) <= count]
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


def model_command(binaries, source, engine, seconds):
    if engine == "open-wbo":
        name = "model.wcnf"
        return maxsat_command(binaries / engine, source / name,
                              options=("-verbosity=0", "-algorithm=5", "-rnd-seed=1", "-rnd-freq=0.01")), name
    requests = {
        "roundingsat": ("model.opb", [str(binaries / "roundingsat"), "--print-sol=1", "--verbosity=0"]),
        "z3": ("optimize.smt2", [str(binaries / "z3"), "-smt2"]),
        "scip": ("model.lp", [sys.executable, "-m", "scripts.claasp_bench.balanced_paper", "--scip-worker",
                              str(max(.1, seconds - 1))]),
    }
    if engine in {"chuffed", "cp-sat"}:
        solver = "chuffed@0.13.2" if engine == "chuffed" else "cp-sat@9.14.6206"
        flags = ["--solver", solver, "--json-stream", "--output-mode", "json", "--output-objective",
                 "--statistics", "--time-limit", str(int(max(.1, seconds - 1) * 1000))]
        if engine == "cp-sat":
            flags.extend(("-p", "1"))
        driver = binaries / "minizinc"
        requests[engine] = ("model.mzn", [str(driver), *flags])
    name, command = requests[engine]
    return [*command, str(source / name)], name


def replay_command(source, engine, seconds):
    if engine == "kissat":
        return kissat_command(Path("bin/kissat"), source / "model.cnf", seed=1)
    command, _ = model_command(Path("bin"), source, engine, seconds)
    if engine == "scip":
        command[0] = "python3"
    return command


def named_assignment(values, columns, prefix=""):
    if not values:
        return None
    return [i if values[prefix + column] else -i for i, column in enumerate(columns, 1)]


def output_affinity():
    return sorted(os.sched_getaffinity(0))


def native_optimize(binaries, source, run, engine, weights, seconds):
    columns = json.loads((source / "columns.json").read_text())
    command, model_name = model_command(binaries, source, engine, seconds)
    write_json(run / "command.json", command)
    elapsed, code, log, rss = timed(binaries, command, run / "solver.log", seconds)
    hard_limit = code in {124, 137}
    status, value, bound, witness, first = "timeout", None, None, None, None
    if engine == "open-wbo":
        token, value, witness = read_maxsat_answer(log, len(columns), returncode=None if hard_limit else code)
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


def run_trial(binaries, source, plan, case, engine, directory, seconds):
    directory.mkdir(parents=True)
    start = now()
    weights = Counter(json.loads((source / "objective.json").read_text())["dimacs_ids"])
    outcome = sat_optimize(binaries, source, directory, weights, seconds) if engine == "kissat" else native_optimize(
        binaries, source, directory, engine, weights, seconds)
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
    version = VERSIONS.get(engine) or "d4edbf7908a9bb951fd181940919e0f3ac7ab1ee"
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


def generate_case(data, case, dst):
    if case.primitive == "Speck-32/64":
        from claasp.representations.constraints.cp.lowering import BooleanMiniZincLowerer
        from claasp.representations.constraints.milp.exporter import LPExporter
        from claasp.representations.constraints.sat.exporters import DimacsExporter

        cnf, lp = speck_suite_models(case.parameters["number_of_rounds"], {"key": 0})
        cp = BooleanMiniZincLowerer().lower(cnf)
        verify_lowering(cnf, lp, cp)
        weights = dict(lp.objective.terms)
        if not weights or set(weights.values()) != {1}:
            raise ValueError("SPECK objective requires unit weights")
        cp = replace(cp, solve="solve minimize sum([" +
                     ", ".join(f"bool2int(v_{name})" for name in weights) + "]);")
        dst.mkdir(parents=True)
        (dst / "objective.json").write_text(json.dumps({
            "variables": list(weights),
            "dimacs_ids": [i for i, name in enumerate(cnf.variables, 1) if name in weights],
        }) + "\n")
        (dst / "model.lp").write_text(LPExporter().export(lp), encoding="ascii")
        (dst / "model.mzn").write_text(cp.source(), encoding="ascii")
        (dst / "model.cnf").write_text(DimacsExporter().export(cnf, include_variable_map=False), encoding="ascii")
    else:
        export_case(case, dst)
        (dst / "model.smt2").unlink()

    objective = json.loads((dst / "objective.json").read_text())
    mzn = (dst / "model.mzn").read_text()
    names = re.findall(r"(?m)^var bool: v_(\w+);$", mzn)
    count = write_wcnf(dst / "model.cnf", objective["dimacs_ids"], dst / "model.wcnf")
    cp_objective = re.findall(r"bool2int\(v_(\w+)\)", mzn.rsplit("solve minimize", 1)[-1])
    if (len(names) != count or len(set(names)) != count
            or Counter(names[i - 1] for i in objective["dimacs_ids"]) != Counter(objective["variables"])
            or Counter(cp_objective) != Counter(objective["variables"])):
        raise ValueError(f"{case.id}: variable mapping or objective differs across encodings")
    write_json(dst / "columns.json", names)
    weights = Counter(objective["dimacs_ids"])
    with (dst / "model.cnf").open() as cnf, (dst / "model.opb").open("w") as opb, (dst / "optimize.smt2").open("w") as smt:
        _, _, n, clauses = next(cnf).split()
        print(f"* #variable= {n} #constraint= {clauses}", file=opb)
        print("min:", *(f"+{v} x{k}" for k, v in weights.items()), ";", file=opb)
        print("(set-option :produce-models true)", file=smt)
        for i in range(1, count + 1):
            print(f"(declare-fun x{i} () Bool)", file=smt)
        for line in cnf:
            if line.startswith("c") or not line.strip():
                continue
            row = list(map(int, line.split()))
            if row[-1] != 0:
                raise ValueError(f"{case.id}: noncanonical DIMACS")
            coeffs = Counter()
            for lit in row[:-1]:
                coeffs[abs(lit)] += 1 if lit > 0 else -1
            print(*(f"{v:+d} x{k}" for k, v in coeffs.items() if v),
                  f">= {1 - sum(lit < 0 for lit in row[:-1])} ;", file=opb)
            clause = " ".join(f"x{lit}" if lit > 0 else f"(not x{-lit})" for lit in row[:-1])
            print(f"(assert (or {clause}))", file=smt)
        terms = " ".join(f"(ite x{i} {weight} 0)" for i, weight in weights.items())
        print(f"(minimize (+ {terms}))\n(check-sat)", file=smt)
        print("(get-value (" + " ".join(f"x{i}" for i in range(1, count + 1)) + "))", file=smt)
    digests = {p.name: sha256_file(p) for p in dst.iterdir()}
    if digests != data["input_sha256"]:
        mismatch = sorted(name for name in digests.keys() | data["input_sha256"].keys()
                          if digests.get(name) != data["input_sha256"].get(name))
        raise ValueError(f"{case.id}: frozen input digests differ for {', '.join(mismatch)}")
    return digests


def verify_build(binaries, solver):
    engine, build = solver["engine"], solver["build"]
    if engine == "scip":
        package = find_spec("pyscipopt")
        extensions = list(Path(package.origin).parent.glob("scip*.so")) if package and package.origin else []
        if len(extensions) != 1 or sha256_file(extensions[0]) != build:
            raise ValueError("PySCIPOpt extension hash differs from manifest")
        return build
    if engine in {"chuffed", "cp-sat"}:
        driver = binaries / "minizinc"
        version = subprocess.check_output([str(driver), "--version"], text=True, timeout=5)
        if not re.search(r"\bversion 2\.9\.4\b", version):
            raise ValueError("common-weight routes require MiniZinc 2.9.4")
        candidates = json.loads(subprocess.check_output([str(driver), "--solvers-json"], text=True, timeout=5))
        name, expected = build.split("@", 1)
        if not any(row.get("version") == expected and
                   (row.get("id", "").endswith("." + name) or name in row.get("tags", ()))
                   for row in candidates):
            raise ValueError(f"MiniZinc solver registry lacks {build}")
        return None
    if sha256_file(binaries / engine) != build:
        raise ValueError(f"{engine}: executable hash differs from manifest")
    return build


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--scip-worker", required=True, type=float)
    args = parser.parse_args()
    scip_worker(args.source, args.scip_worker)
