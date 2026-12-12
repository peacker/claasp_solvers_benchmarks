"""Run a frozen one-core options screen in an isolated campaign directory."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import random
import subprocess
import time

from .maxsat import read_answer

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
TRIAL_SECONDS = 300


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
    common = {
        "kissat": [f"--seed={seed}"],
        "open-wbo": ["-verbosity=0", "-algorithm=5", f"-rnd-seed={seed}"],
    }
    return [str(binary), *common[solver], *options, str(source)]


def collect_answer(solver, source, log, code):
    if solver == "kissat":
        if code not in {10, 20}:
            raise ValueError(f"unexpected Kissat exit {code}")
        status = "sat" if code == 10 else "unsat"
        cost = witness = None
        stdout = log.splitlines()
        expected = "s SATISFIABLE" if status == "sat" else "s UNSATISFIABLE"
        if expected not in stdout:
            raise ValueError("Kissat status disagrees with its exit code")
        if status == "sat":
            witness = [int(bit) for line in stdout if line.startswith("v ")
                       for bit in line[2:].split() if bit != "0"]
    else:
        with source.open() as stream:
            variables = int(stream.readline().split()[2])
        status, cost, witness = read_answer(log, variables)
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
        _, cost, witness = read_answer(log.read_text(errors="replace"), variables)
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


def control(root, solver, binary, timer, configurations):
    cases = {
        "kissat": [("sat", "p cnf 1 1\n1 0\n"), ("unsat", "p cnf 1 2\n1 0\n-1 0\n")],
        "open-wbo": [("optimal", "p wcnf 1 2 3\n3 1 0\n2 -1 0\n")],
    }
    checks = []
    for expected, contents in cases[solver]:
        source = root / f"control-{expected}.{cases_suffix(solver)}"
        source.write_text(contents)
        for name, options in configurations.items():
            command = solver_command(solver, binary, options, 1, source)
            result = run_trial(solver, command, source, root / "control" / expected / name, 10, timer)
            if result["status"] != expected or (expected == "optimal" and result["objective"] != 2):
                raise ValueError(f"control failed for {solver}/{name}: {result}")
            checks.append(result)
    write_json(root / "control-results.json", checks)


def cases_suffix(solver):
    return {"kissat": "cnf", "open-wbo": "wcnf"}[solver]


def trial_blocks(plan, rng):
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


def campaign(root):
    start = time.monotonic()
    plan = json.loads((root / "plan.json").read_text())
    solver = plan["solver"]
    binary = root / "bin" / solver
    staged_timer = root / "bin" / "gnu-time"
    timer = staged_timer if staged_timer.exists() else Path("/usr/bin/time")
    affinity = os.sched_getaffinity(0)
    if len(affinity) != 1 or os.getpriority(os.PRIO_PROCESS, 0) != 19:
        raise ValueError("launch with one logical CPU and nice 19")
    if sha256_file(binary) != plan["binary_sha256"]:
        raise ValueError("binary digest mismatch")
    if len(plan["cases"]) != 12:
        raise ValueError("expected twelve cases")
    names = plan.get("configurations", list(OPTIONS[solver]))
    if len(names) != len(set(names)) or "default" not in names or len(names) < 2:
        raise ValueError("expected a distinct list of configurations including the default")
    configurations = {name: OPTIONS[solver][name] for name in names}
    rng = random.Random(983111)
    blocks = trial_blocks(plan, rng)
    budget = plan.get("budget_seconds")
    block_allowance = (TRIAL_SECONDS + 4) * len(configurations) + 10
    if budget is not None and (type(budget) is not int or budget <= block_allowance):
        raise ValueError("campaign time budget must accommodate at least one complete matched block")
    properties = {**plan, "platform": platform.platform(), "affinity": sorted(affinity),
                  "started_at": now(), "trials": len(blocks) * len(names),
                  "timer_sha256": sha256_file(timer)}
    write_json(root / "campaign.json", properties)
    control(root, solver, binary, timer, configurations)
    for case in plan["cases"]:
        source = root / "models" / f"{case['id']}.{cases_suffix(solver)}"
        if sha256_file(source) != case["sha256"]:
            raise ValueError(f"input digest mismatch: {source}")
    rows = []
    termination = "all_trials"
    for case, seed in blocks:
        if budget is not None and time.monotonic() - start + block_allowance > budget:
            termination = "campaign_budget"
            break
        source = root / "models" / f"{case['id']}.{cases_suffix(solver)}"
        configs = list(configurations.items())
        rng.shuffle(configs)
        for name, options in configs:
            trial = root / "runs" / case["id"] / str(seed) / name
            command = solver_command(solver, binary, options, seed, source)
            result = run_trial(solver, command, source, trial, TRIAL_SECONDS, timer)
            expected = case["expected_status"]
            if solver == "kissat" and expected in {"sat", "unsat"} and result["status"] not in {expected, "timeout"}:
                raise ValueError(f"decision for {case['id']} differs from reference status {expected}")
            row = {**result, "case": case["id"], "input_sha256": case["sha256"],
                   "seed": seed, "configuration": name, "cores": 1, "timeout_seconds": TRIAL_SECONDS}
            write_json(trial / "result.json", row)
            rows.append(row)
            write_json(root / "checkpoint.json", {"finished": False, "results": rows})
            print(len(rows), case["id"], seed, name, result["status"], flush=True)
    write_json(root / "checkpoint.json", {"finished": True, "results": rows, "finished_at": now(),
                                          "termination": termination})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    campaign(parser.parse_args().root.resolve())
