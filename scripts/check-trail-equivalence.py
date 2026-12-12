"""Compare verified, projected linear trail sets from the staged Chuffed and Z3 models."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from shutil import copyfile
import signal
import subprocess
import sys
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.claasp_bench.linear_calibration import build_relation, check_assignment
from scripts.claasp_bench.loader import load_benchmarks
from scripts.claasp_bench.results import write_json


SMT_VALUE = re.compile(r"\(define-fun\s+(\w+)\s*\(\)\s*Bool\s+(true|false)\s*\)")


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


def extract_assignment(solver, stdout):
    if solver == "z3":
        status = stdout.splitlines()[0].strip() if stdout.splitlines() else ""
        return status, {name: int(value == "true") for name, value in SMT_VALUE.findall(stdout)}
    events = [json.loads(line) for line in stdout.splitlines() if line.startswith("{")]
    for event in events:
        if event["type"] == "solution":
            values = event["output"]["json"]
            return "sat", {name[2:]: int(value) for name, value in values.items() if name.startswith("v_")}
        if event["type"] == "status" and event["status"] == "UNSATISFIABLE":
            return "unsat", {}
    return "unknown", {}


def enumerate_model(solver, model, source, output, deadline, limit):
    variables = tuple(model.smt_formula().variables)
    blocking = {name for group in model._unit_arrays.values() for name in group}
    blocking.update(name for operands in model._edges.values() for group in operands for name in group)
    projection = tuple(name for name in variables if name in blocking)
    staged = source / ("model.mzn" if solver == "chuffed" else "model.smt2")
    mode = "solve satisfy;" if solver == "chuffed" else "(check-sat)"
    text = staged.read_text().rstrip()
    if not projection or not text.endswith(mode):
        raise ValueError("unexpected query or empty trail projection")
    prefix = text[:-len(mode)].rstrip() + "\n"
    result = {"status": "running", "input_sha256": digest(staged),
              "projection_columns": len(projection),
              "projection_sha256": hashlib.sha256("\n".join(projection).encode()).hexdigest(),
              "queries": 0, "solver_wall_seconds": 0, "trails": {}}
    output.mkdir(parents=True)
    extension = staged.suffix
    blocks = []
    while monotonic() < deadline:
        query = output / f"query-{result['queries']:03}{extension}"
        query.write_text(prefix + "".join(blocks) + mode + "\n")
        if solver == "chuffed":
            command = ["minizinc", "--solver", "chuffed", "--json-stream", "--output-mode", "json", "-p", "1", str(query)]
        else:
            command = ["z3", "-smt2", "-model", "parallel.enable=false", "sat.threads=1",
                       "smt.threads=1", str(query)]
        code, stdout, stderr, elapsed = run_query(command, output, max(0.001, min(120, deadline - monotonic())))
        query.with_suffix(".stdout").write_text(stdout)
        query.with_suffix(".stderr").write_text(stderr)
        result["queries"] += 1
        result["solver_wall_seconds"] += elapsed
        if code is None:
            result["status"] = "time_limit"
            break
        if code != 0:
            result["status"] = "solver_error"
            result["error"] = f"solver exited with code {code}; see {query.name}"
            break
        answer, assignment = extract_assignment(solver, stdout)
        if answer == "unsat":
            result["status"] = "complete"
            break
        if answer != "sat":
            result["status"] = "unknown"
            break
        if set(assignment) != set(variables):
            raise ValueError("incomplete solver assignment")
        evidence = check_assignment(model, assignment, 0, model.maximum_weight)
        key = "".join(str(assignment[name]) for name in projection)
        if key in result["trails"]:
            raise ValueError("semantic blocker allowed a duplicate trail")
        if len(result["trails"]) == limit:
            result["status"] = "trail_limit"
            break
        result["trails"][key] = evidence["signed_correlation"]
        if solver == "chuffed":
            literals = [("not " if assignment[name] else "") + f"v_{name}" for name in projection]
            blocks.append("constraint " + r" \/ ".join(literals) + ";\n")
        else:
            literals = [f"(not {name})" if assignment[name] else name for name in projection]
            blocks.append("(assert (or " + " ".join(literals) + "))\n")
        checkpoint(output / "result.json", result)
    if result["status"] == "running":
        result["status"] = "time_limit"
    checkpoint(output / "result.json", result)
    return result


def checkpoint(path, data):
    temporary = path.with_suffix(".tmp")
    write_json(temporary, data)
    temporary.replace(path)


def prepare(capsule, staged_models, manifests):
    verification = json.loads((staged_models / "verification.json").read_text())
    inputs = {name: sha for sha, name in (
        line.split(maxsplit=1) for line in (staged_models / "MODEL-SHA256SUMS").read_text().splitlines()
    )}
    cases = []
    for case in sorted(load_benchmarks(manifests), key=lambda case: case.execution.task["source_case"]):
        if (case.goal != "decide_weight_threshold" or case.parameters.get("endpoints") != "fixed"
                or case.execution.num_threads != 1 or case.analysis != "linear"):
            continue
        name = case.execution.task["source_case"]
        destination = capsule / "models" / name
        destination.mkdir(parents=True)
        hashes = {}
        for filename in ("model.mzn", "model.smt2"):
            relative = Path("claasp") / name / filename
            origin = staged_models / relative
            expected = inputs[str(relative)]
            if digest(origin) != expected:
                raise ValueError(f"staged source hash mismatch for {relative}")
            copyfile(origin, destination / filename)
            hashes[filename] = expected
        cases.append({"name": name, "parameters": case.parameters, "sha256": hashes,
                      "expected": case.execution.expected_status})
    if not cases:
        raise ValueError("no one-core fixed-endpoint linear threshold cases")
    checkpoint(capsule / "plan.json", {"claasp_revision": verification["claasp_revision"], "cases": cases})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capsule", type=Path)
    parser.add_argument("--prepare", type=Path, help="copy fixed-mask models from an existing staged export")
    parser.add_argument("--manifests", type=Path, default=Path("benchmarks/trail-comparison-01"))
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--max-trails", type=int, default=32)
    args = parser.parse_args()
    if args.prepare:
        prepare(args.capsule, args.prepare, args.manifests)
        return
    deadline = monotonic() + args.seconds
    if args.seconds <= 0 or args.max_trails <= 0:
        parser.error("seconds and max-trails must be positive")
    root = args.capsule.resolve()
    plan = json.loads((root / "plan.json").read_text())
    print("CPU affinity", sorted(os.sched_getaffinity(0)), flush=True)
    report = {"platform": "AMD EPYC 7763 container", "claasp_revision": plan["claasp_revision"],
              "budget_seconds": args.seconds, "max_trails_per_solver": args.max_trails, "cases": []}
    for case in plan["cases"]:
        source = root / "models" / case["name"]
        for filename, expected in case["sha256"].items():
            if digest(source / filename) != expected:
                raise ValueError(f"hash mismatch for {case['name']}/{filename}")
        model, _ = build_relation(case["parameters"], "linear")
        row = {"case": case["name"], "parameters": case["parameters"], "solvers": {}}
        for solver in ("chuffed", "z3"):
            if monotonic() >= deadline:
                break
            measures = enumerate_model(solver, model, source, root / "runs" / case["name"] / solver,
                                       deadline, args.max_trails)
            trails = measures.pop("trails")
            row["solvers"][solver] = {**measures, "trail_count": len(trails), "trails": trails}
        outcomes = list(row["solvers"].values())
        row["complete"] = len(outcomes) == 2 and all(item["status"] == "complete" for item in outcomes)
        row["same_trails"] = outcomes[0]["trails"] == outcomes[1]["trails"] if row["complete"] else None
        if row["complete"] and case["expected"] in {"sat", "unsat"}:
            row["expected_count_relation_holds"] = (bool(outcomes[0]["trails"]) == (case["expected"] == "sat"))
        report["cases"].append(row)
        checkpoint(root / "checkpoint.json", report)
        print(case["name"], [(key, value["status"], value["trail_count"]) for key, value in row["solvers"].items()],
              "same", row["same_trails"], flush=True)
        if monotonic() >= deadline:
            break
    report["finished"] = True
    checkpoint(root / "checkpoint.json", report)


if __name__ == "__main__":
    main()
