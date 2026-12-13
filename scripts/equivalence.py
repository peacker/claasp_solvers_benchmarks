"""Compare exhaustive projected Boolean solution sets from staged solver models."""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
from shutil import copyfile
import signal
import subprocess
from time import monotonic

from scripts.results import write_json


Assignment = dict[str, int]
SMT_VALUE = re.compile(r"\(define-fun\s+(\w+)\s*\(\)\s*Bool\s+(true|false)\s*\)")


@dataclass(frozen=True)
class Backend:
    model_file: str
    command: tuple[str, ...]
    read_answer: Callable[[str], tuple[str, Assignment]]
    render_query: Callable[[str, list[Assignment]], str]


def read_z3(stdout):
    status = stdout.partition("\n")[0].strip()
    return status, {name: int(value == "true") for name, value in SMT_VALUE.findall(stdout)}


def read_minizinc(stdout):
    for line in stdout.splitlines():
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        if event["type"] == "solution":
            values = event["output"]["json"]
            return "sat", {name[2:]: value for name, value in values.items() if name.startswith("v_")}
        if event["type"] == "status" and event["status"] == "UNSATISFIABLE":
            return "unsat", {}
    return "unknown", {}


def block_smt(assignment):
    literals = [f"(not {name})" if value else name for name, value in assignment.items()]
    return "(assert (or " + " ".join(literals) + "))"


def block_minizinc(assignment):
    literals = [("not " if value else "") + f"v_{name}" for name, value in assignment.items()]
    return "constraint " + r" \/ ".join(literals) + ";"


def render_with_blockers(text, blocked, *, solve, blocker):
    prefix, marker, tail = text.rstrip().rpartition(solve)
    if not marker or tail:
        raise ValueError(f"model must end with {solve!r}")
    return "\n".join([prefix.rstrip(), *(blocker(trail) for trail in blocked), solve, ""])


def minizinc_backend(solver):
    return Backend(
        "model.mzn", ("minizinc", "--solver", solver, "--json-stream", "--output-mode", "json", "-p", "1"),
        read_minizinc, partial(render_with_blockers, solve="solve satisfy;", blocker=block_minizinc),
    )


def backend_for(name):
    if name == "z3":
        return Backend(
            "model.smt2", ("z3", "-smt2", "-model", "parallel.enable=false", "sat.threads=1", "smt.threads=1"),
            read_z3, partial(render_with_blockers, solve="(check-sat)", blocker=block_smt),
        )
    if name == "chuffed":
        return minizinc_backend(name)
    if re.fullmatch(r"minizinc:[a-zA-Z0-9][a-zA-Z0-9_.@-]*", name):
        return minizinc_backend(name.split(":", 1)[1])
    raise argparse.ArgumentTypeError(f"unknown backend {name!r} (use z3, chuffed, or minizinc:SOLVER)")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_query(command, directory, seconds):
    start = monotonic()
    with subprocess.Popen(command, cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, start_new_session=True) as process:
        try:
            stdout, stderr = process.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = process.communicate()
            return None, stdout, stderr, monotonic() - start
    return process.returncode, stdout, stderr, monotonic() - start


def checkpoint(path, data):
    temporary = path.with_suffix(".tmp")
    write_json(temporary, data)
    temporary.replace(path)


def enumerate_projected(backend, model, output, variables, projection, verify, deadline, limit):
    text = model.read_text()
    variables = set(variables)
    output = output.resolve()
    output.mkdir(parents=True)
    result = {"status": "time_limit", "input_sha256": digest(model),
              "projection_columns": len(projection),
              "projection_sha256": hashlib.sha256("\n".join(projection).encode()).hexdigest(),
              "queries": 0, "solver_wall_seconds": 0, "trails": {}}
    blocked = []
    while monotonic() < deadline:
        query = output / f"query-{result['queries']:03}{model.suffix}"
        query.write_text(backend.render_query(text, blocked))
        seconds = min(120, deadline - monotonic())
        if seconds <= 0:
            break
        code, stdout, stderr, elapsed = run_query([*backend.command, str(query)], output, seconds)
        query.with_suffix(".stdout").write_text(stdout)
        query.with_suffix(".stderr").write_text(stderr)
        result["queries"] += 1
        result["solver_wall_seconds"] += elapsed
        if code is None:
            break
        if code != 0:
            result.update(status="solver_error", error=f"solver exited with code {code} (see {query.name})")
            break
        answer, assignment = backend.read_answer(stdout)
        if answer == "unsat":
            result["status"] = "complete"
            break
        if answer != "sat":
            result["status"] = "unknown"
            break
        if set(assignment) != variables or any(bit not in (0, 1) for bit in assignment.values()):
            raise ValueError(f"expected a complete Boolean assignment in {query.name}")
        characteristic = {name: int(assignment[name]) for name in projection}
        key = "".join(map(str, characteristic.values()))
        if key in result["trails"]:
            raise ValueError(f"blocker allowed a duplicate projected assignment in {query.name}")
        evidence = verify(assignment)
        if len(blocked) == limit:
            result["status"] = "trail_limit"
            break
        result["trails"][key] = evidence
        blocked.append(characteristic)
        checkpoint(output / "result.json", {**result, "status": "running"})

    result["trail_count"] = len(blocked)
    checkpoint(output / "result.json", result)
    return result


def check_equivalence(backends, source, output, variables, projection, verify, deadline, limit):
    """Check two or more adapters over one projection and a shared witness verifier.

    Each adapter reads the same named Boolean variables from its own input
    format. The verifier returns comparable evidence for each projection.
    Equality is reported only after every backend has exhausted its search.
    """
    variables, projection = tuple(variables), tuple(projection)
    if len(backends) < 2 or not projection or len(projection) != len(set(projection)):
        raise ValueError("expected at least two backends and a nonempty projection without duplicates")
    if not set(projection).issubset(variables) or limit < 1:
        raise ValueError("projection must use model variables and the solution limit must be positive")
    outcomes = {}
    for name, backend in backends.items():
        if monotonic() >= deadline:
            break
        outcomes[name] = enumerate_projected(
            backend, source / backend.model_file, output / name, variables, projection, verify, deadline, limit,
        )
    complete = len(outcomes) == len(backends) and all(row["status"] == "complete" for row in outcomes.values())
    trail_sets = [row["trails"] for row in outcomes.values()]
    return {"solvers": outcomes, "complete": complete,
            "same_trails": all(trails == trail_sets[0] for trails in trail_sets[1:]) if complete else None}


def prepare(capsule, staged_models, manifests, model_files, analysis, endpoints):
    from scripts.loader import load_benchmarks

    verification = json.loads((staged_models / "verification.json").read_text())
    inputs = {name: sha for sha, name in (
        line.split(maxsplit=1) for line in (staged_models / "MODEL-SHA256SUMS").read_text().splitlines()
    )}
    cases = {}
    for case in sorted(load_benchmarks(manifests), key=lambda item: item.execution.task.get("source_case", item.id)):
        if (case.goal != "decide_weight_threshold" or case.analysis != analysis or case.execution.num_threads != 1
                or (endpoints != "all" and case.parameters.get("endpoints") != endpoints)):
            continue
        name = case.execution.task.get("source_case", case.id)
        expected = case.execution.expected_status
        if name in cases:
            if cases[name]["parameters"] != case.parameters or cases[name]["expected"] != expected:
                raise ValueError(f"conflicting benchmark settings for staged case {name}")
            continue
        destination = capsule / "models" / name
        destination.mkdir(parents=True)
        hashes = {}
        for filename in model_files:
            relative = Path("claasp") / name / filename
            origin = staged_models / relative
            checksum = inputs[relative.as_posix()]
            if digest(origin) != checksum:
                raise ValueError(f"staged source hash mismatch for {relative}")
            copyfile(origin, destination / filename)
            hashes[filename] = checksum
        cases[name] = {"name": name, "parameters": case.parameters, "analysis": analysis, "sha256": hashes,
                       "expected": expected}
    if not cases:
        raise ValueError("no selected one-core trail threshold cases")
    checkpoint(capsule / "plan.json", {"claasp_revision": verification["claasp_revision"], "cases": list(cases.values())})


def check_trail_case(case, backends, root, deadline, limit):
    from scripts.generate_model import build_relation
    from scripts.verify_trail import check_assignment

    source = root / "models" / case["name"]
    for filename in {backend.model_file for backend in backends.values()}:
        if digest(source / filename) != case["sha256"][filename]:
            raise ValueError(f"hash mismatch for {case['name']}/{filename}")
    analysis = case.get("analysis", "linear")
    if analysis not in {"linear", "differential"}:
        raise ValueError(f"unsupported trail analysis {analysis!r}")
    model, formula = build_relation(case["parameters"], analysis)
    semantic_bits = {name for group in model._unit_arrays.values() for name in group}
    if analysis == "linear":
        semantic_bits.update(name for operands in model._edges.values() for group in operands for name in group)
    projection = tuple(name for name in formula.variables if name in semantic_bits)
    statistic = "signed_correlation" if analysis == "linear" else "probability"

    def verify(assignment):
        return check_assignment(model, assignment, 0, model.maximum_weight, analysis)[statistic]

    outcome = check_equivalence(backends, source, root / "runs" / case["name"], formula.variables,
                                projection, verify, deadline, limit)
    row = {"case": case["name"], "parameters": case["parameters"], "analysis": analysis, **outcome}
    if row["complete"] and case["expected"] in {"sat", "unsat"}:
        row["expected_count_relation_holds"] = all(
            bool(result["trails"]) == (case["expected"] == "sat") for result in row["solvers"].values()
        )
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capsule", type=Path)
    parser.add_argument("--prepare", type=Path, help="copy the selected models from a staged export")
    parser.add_argument("--manifests", type=Path, help="benchmark cases to select when preparing a capsule")
    parser.add_argument("--analysis", choices=("linear", "differential"), default="linear")
    parser.add_argument("--endpoints", choices=("fixed", "free", "all"), default="fixed")
    parser.add_argument("--backend", action="append", help="repeat for each backend (z3, chuffed, or minizinc:SOLVER)")
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--max-trails", type=int, default=32)
    args = parser.parse_args()
    names = args.backend or ["chuffed", "z3"]
    try:
        backends = {name: backend_for(name) for name in names}
    except argparse.ArgumentTypeError as error:
        parser.error(str(error))
    if len(backends) != len(names) or len({backend.command for backend in backends.values()}) < len(names):
        parser.error("each selected backend must be distinct")
    if len(backends) < 2:
        parser.error("select at least two backends")
    if args.prepare:
        if args.manifests is None:
            parser.error("--prepare requires --manifests")
        formats = dict.fromkeys(backend.model_file for backend in backends.values())
        prepare(args.capsule, args.prepare, args.manifests, formats, args.analysis, args.endpoints)
        return 0
    if args.seconds <= 0 or args.max_trails <= 0:
        parser.error("seconds and max-trails must be positive")

    root = args.capsule.resolve()
    plan = json.loads((root / "plan.json").read_text())
    deadline = monotonic() + args.seconds
    report = {"claasp_revision": plan["claasp_revision"], "budget_seconds": args.seconds,
              "max_trails_per_solver": args.max_trails, "backends": names, "cases": []}
    if hasattr(os, "sched_getaffinity"):
        report["cpu_affinity"] = sorted(os.sched_getaffinity(0))
    for case in plan["cases"]:
        if monotonic() >= deadline:
            break
        row = check_trail_case(case, backends, root, deadline, args.max_trails)
        report["cases"].append(row)
        checkpoint(root / "checkpoint.json", report)
        print(case["name"], [(name, result["status"], result["trail_count"])
                             for name, result in row["solvers"].items()], "same", row["same_trails"], flush=True)

    report["finished"] = True
    report["complete"] = len(report["cases"]) == len(plan["cases"]) and all(row["complete"] for row in report["cases"])
    checkpoint(root / "checkpoint.json", report)
    if any(row["same_trails"] is False or row.get("expected_count_relation_holds") is False for row in report["cases"]):
        return 1
    return 0 if report["complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
