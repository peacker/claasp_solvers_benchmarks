"""Solver inputs, commands, and answer checks for Boolean solver configurations."""

from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory
import time

from .known_answer import KnownAnswer
from .linear_calibration import build_relation, speck_suite_models
from .native_inputs import at_most
from .upstream_solver_io import (
    kissat_command, maxsat_command, read_kissat_answer, read_maxsat_answer, verified_wcnf_cost, write_wcnf,
)

ROUTES = {
    "kissat": ("decide_weight_threshold", "SAT"),
    "open-wbo": ("minimize_trail_weight", "MAXSAT"),
}

OPTIONS = {
    "kissat": {
        "default": (),
        "sat": ("--sat",),
        "unsat": ("--unsat",),
        "no-eliminate": ("--eliminate=false",),
    },
    "open-wbo": {
        "default": ("-rnd-freq=0.01",),
        "no-random-branching": ("-rnd-freq=0",),
        "no-lcm": ("-rnd-freq=0.01", "-no-lcm"),
        "no-random-branching-no-lcm": ("-rnd-freq=0", "-no-lcm"),
    },
}
SEEDS = (1, 33, 65)


def generate_input(case, spec, solver, destination):
    if destination.exists():
        raise ValueError(f"output already exists: {destination}")
    with TemporaryDirectory() as tmp:
        cnf = destination if solver == "kissat" else Path(tmp) / "model.cnf"
        parameters = case.parameters
        if parameters.get("variant") == "keccak800":
            from claasp.primitives import Keccak
            from claasp.representations.constraints.sat.exporters import DimacsExporter
            from claasp.representations.constraints.sat.trails import WordXorLinearSATModel

            model = WordXorLinearSATModel(Keccak(parameters["number_of_rounds"], 32),
                                          nonzero_input="plaintext", maximum_weight=parameters["weight_limit"])
            text = DimacsExporter().export(model.cnf_formula(), include_variable_map=False)
            with cnf.open("x", encoding="ascii") as stream:
                stream.write(text)
        else:
            count, clauses, weights = boolean_relation(case, spec)
            with cnf.open("x") as stream:
                print("p cnf", count, len(clauses), file=stream)
                for clause in clauses:
                    print(*clause, 0, file=stream)
            if solver == "open-wbo":
                if not weights:
                    raise ValueError("MaxSAT route requires an exact integral Boolean objective")
                write_wcnf(cnf, weights, destination)
    digest = sha256_file(destination)
    expected = spec.get("input_sha256")
    if isinstance(expected, dict):
        expected = expected.get("model." + cases_suffix(solver))
    if expected and digest != expected:
        raise ValueError(f"{case.id}: generated solver input differs from the frozen hash")
    return digest


def boolean_relation(case, spec):
    parameters = case.parameters
    if spec.get("input_encoding") == "speck-suite-cnf":
        formula, lp = speck_suite_models(parameters["number_of_rounds"], parameters["fixed_input_differences"])
        objective = dict(lp.objective.terms)
        if not objective or set(objective.values()) != {1}:
            raise ValueError("SPECK suite requires a unit-weight objective")
        weights = [i for i, name in enumerate(formula.variables, 1) if name in objective]
        if len(weights) != len(objective):
            raise ValueError("SPECK objective variables are missing from the CNF")
        if "weight_limit" in parameters:
            count, extra = at_most(weights, parameters["weight_limit"], formula.variable_count)
            return count, (*formula.clauses, *extra), weights
        return formula.variable_count, formula.clauses, weights

    model, relation = build_relation(parameters, case.analysis)
    weights = []
    if not model._probability_bits and model._weight_names:
        positions = {name: i for i, name in enumerate(relation.variables, 1)}
        weights = [positions[name] for name in model._weight_names]
    return len(relation.variables), relation.assertions, weights


def unavailable(trial, case, binary):
    solver = trial["solver"]
    engine = solver["engine"]
    if engine not in ROUTES:
        return "solver has no declarative adapter"
    if solver["configuration"] not in OPTIONS[engine]:
        return "configuration has no declarative adapter"
    variant = case.parameters.get("variant")
    supported_relation = variant in {"present-80", "simon-32-64", "des", "ascon"} or (
        (variant == "speck-32-64" and case.analysis == "differential")
        or (variant == "keccak800" and case.analysis == "linear" and engine == "kissat")
    )
    if case.goal != ROUTES[engine][0] or case.analysis not in {"linear", "differential"} or not supported_relation:
        return "case relation or task has no adapter for this solver"
    if trial["cores"] != 1 and "portfolio" not in trial:
        return "this adapter requires a one-core budget or a qualified portfolio"
    if not binary.is_file() or not os.access(binary, os.X_OK):
        return "requested solver executable is unavailable"
    return None


def verify_build(engine, binary, build):
    digest = sha256_file(binary)
    if len(build) == 64:
        if digest != build:
            raise ValueError(f"{engine}: executable hash differs from manifest")
    elif engine == "kissat":
        reported = subprocess.check_output([str(binary), "--id"], text=True, timeout=5).strip()
        if reported != build:
            raise ValueError(f"{engine}: source revision differs from manifest")
    else:
        raise ValueError(f"{engine}: this adapter requires an executable SHA-256")
    return digest


def sha256_file(path):
    # The containers ship Python 3.10.
    with path.open("rb") as stream:
        digest = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def verify_witness(path, model, expected_cost):
    if expected_cost is not None and path.suffix == ".wcnf":
        penalty = verified_wcnf_cost(path, model)
        if penalty is not None:
            if penalty != expected_cost:
                raise ValueError(f"witness cost {penalty} differs from solver cost {expected_cost}")
            return
    values = {}
    with path.open() as source:
        lines = (line.split() for line in source if line.strip() and not line.startswith("c"))
        header = next(lines)
        variables, clauses = map(int, header[2:4])
        hard = int(header[4]) if header[1] == "wcnf" else None
        for literal in model:
            index = abs(literal)
            if index > variables or index in values:
                raise ValueError("unexpected or duplicate witness variable")
            values[index] = literal > 0
        penalty = 0
        rows = 0
        for row in lines:
            rows += 1
            weight = int(row.pop(0)) if hard is not None else None
            if row.pop() != "0":
                raise ValueError("clause lacks its DIMACS terminator")
            literals = list(map(int, row))
            if any(values.get(abs(literal)) == (literal > 0) for literal in literals):
                continue
            if weight is None or weight >= hard:
                raise ValueError(f"witness violates hard clause {rows}")
            if any(abs(literal) not in values for literal in literals):
                raise ValueError(f"witness leaves soft clause {rows} unassigned")
            penalty += weight
    if clauses != rows:
        raise ValueError("input clause count differs from its header")
    if hard is not None and penalty != expected_cost:
        raise ValueError(f"witness cost {penalty} differs from solver cost {expected_cost}")


def solver_command(solver, binary, options, seed, source):
    if solver == "kissat":
        return kissat_command(binary, source, seed=seed, options=options)
    if solver == "open-wbo":
        return maxsat_command(binary, source, options=("-verbosity=0", "-algorithm=5", f"-rnd-seed={seed}", *options))
    raise KeyError(solver)


def collect_answer(solver, source, log, code):
    if solver == "kissat":
        status, witness = read_kissat_answer(log, code)
        cost = None
    else:
        with source.open() as stream:
            variables = int(stream.readline().split()[2])
        status, cost, witness = read_maxsat_answer(log, variables, returncode=code)
        if (code, status) not in {(20, "infeasible"), (30, "optimal"), (10, "feasible")}:
            raise ValueError(f"inconsistent Open-WBO answer {status} with exit {code}")
    if witness is not None:
        verify_witness(source, witness, cost)
    return {
        "status": status, "objective": cost, "bound": cost if status == "optimal" else None,
        "witness_verified": witness is not None,
        "proof_verified": False,
    }


def run_trial(solver, command, source, destination, seconds, timer):
    destination.mkdir(parents=True)
    log = destination / "solver.log"
    usage = destination / "resources.txt"
    started_at = now()
    start = time.monotonic()
    with log.open("w") as stream:
        process = subprocess.run(
            [str(timer), "-q", "-f", "%M", "-o", str(usage), "timeout",
             "--kill-after=1s", f"{seconds}s", *command], stdout=stream, stderr=subprocess.STDOUT,
        )
    elapsed = time.monotonic() - start
    status = {"status": "timeout", "objective": None, "bound": None,
              "witness_verified": False, "proof_verified": False}
    timed_out = process.returncode == 124 or (process.returncode == 137 and elapsed >= seconds)
    if not timed_out:
        status = collect_answer(solver, source, log.read_text(errors="replace"), process.returncode)
    elif solver == "open-wbo":
        with source.open() as stream:
            variables = int(stream.readline().split()[2])
        _, cost, witness = read_maxsat_answer(log.read_text(errors="replace"), variables, returncode=None)
        if cost is not None and witness is not None:
            verify_witness(source, witness, cost)
            status.update(objective=cost, witness_verified=True)
    memory = usage.read_text().strip() if usage.exists() else ""
    return {
        **status, "command": command, "exit_code": process.returncode,
        "started_at": started_at, "wall_seconds": elapsed,
        "peak_rss_bytes": int(memory) * 1024 if memory.isdigit() else None,
        "peak_memory_method": "gnu_time_maximum_resident_set_size",
        "affinity": sorted(os.sched_getaffinity(0)),
    }


def run_control(solver, command, source, directory, timer):
    row = run_trial(solver, command, source, directory, 10, timer)
    return row, row["objective"]


def known_answer_controls(root, solver, binary, timer, configurations):
    cases = {
        "kissat": [
            (KnownAnswer("sat"), "p cnf 1 1\n1 0\n"),
            (KnownAnswer("unsat"), "p cnf 1 2\n1 0\n-1 0\n"),
        ],
        "open-wbo": [(KnownAnswer("optimal", 2), "p wcnf 1 2 3\n3 1 0\n2 -1 0\n")],
    }
    for expected, contents in cases[solver]:
        source = root / f"control-{expected.status}.{cases_suffix(solver)}"
        source.write_text(contents)
        for name, options in configurations.items():
            command = solver_command(solver, binary, options, 1, source)
            directory = root / "control" / expected.status / name
            yield f"{solver}/{name}", expected, partial(run_control, solver, command, source, directory, timer)


def cases_suffix(solver):
    return {"kissat": "cnf", "open-wbo": "wcnf"}[solver]


def trial_blocks(plan, rng):
    """Recover matched case and seed order for legacy capsule imports."""
    seeds = plan.get("seeds", SEEDS)
    if not seeds or len(seeds) != len(set(seeds)) or any(type(seed) is not int or seed < 1 for seed in seeds):
        raise ValueError("expected distinct positive seeds")
    if "budget_seconds" in plan:
        # Cover every case at the current seed before starting the next seed.
        blocks = []
        for seed in seeds:
            cases = list(plan["cases"])
            rng.shuffle(cases)
            blocks.extend((case, seed) for case in cases)
    else:
        blocks = [(case, seed) for case in plan["cases"] for seed in seeds]
        rng.shuffle(blocks)
    return blocks
