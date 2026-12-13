"""Qualify two NUMA-bound solver lanes with matched solo and concurrent timings."""

from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import ctypes
from datetime import datetime, timezone
import multiprocessing
import os
from pathlib import Path
from statistics import median

from scripts.results import write_json

LANES = ((0, 0), (64, 1))  # (first physical CPU, socket and local NUMA node)
REPEATS = 3
PILOT_CAP_SECONDS = 180
MEDIAN_TOLERANCE = 0.05
TRIAL_TOLERANCE = 0.10


def bind_lane(cores, lane):
    cpu_start, node = lane
    cpus = set(range(cpu_start, cpu_start + cores))
    os.sched_setaffinity(0, cpus)
    if os.sched_getaffinity(0) != cpus:
        raise RuntimeError(f"could not isolate CPUs {sorted(cpus)}")
    # Linux MPOL_BIND restricts allocations to this local NUMA node.
    library = ctypes.CDLL("libnuma.so.1", use_errno=True)
    mask = (ctypes.c_ulong * 1)(1 << node)
    if library.set_mempolicy(2, mask, ctypes.sizeof(mask) * 8) != 0:
        raise OSError(ctypes.get_errno(), f"could not bind memory to NUMA node {node}")


def check_topology():
    physical = set()
    allowed = os.sched_getaffinity(0)
    for start, node in LANES:
        for cpu in range(start, start + 8):
            device = Path(f"/sys/devices/system/cpu/cpu{cpu}")
            topology = device / "topology"
            package = int((topology / "physical_package_id").read_text())
            core = int((topology / "core_id").read_text())
            if (cpu not in allowed or not (device / f"node{node}").exists() or package != node
                    or (package, core) in physical):
                raise ValueError(f"CPU {cpu} is not a distinct allowed core on socket {node}")
            physical.add((package, core))


def choose_controls(jobs):
    controls = []
    used = set()
    for cores in (1, 4, 8):
        eligible = [job for job in jobs if job["cores"] == cores and 1 <= job.get("control_seconds", 0) <= 120]
        if not eligible:
            raise ValueError(f"no conclusive Gurobi control lasting 1–120 seconds at {cores} cores")
        job = min(eligible, key=lambda job: (
            not 10 <= job["control_seconds"] <= 120,
            job["original"]["primitive"] in used,
            abs(job["control_seconds"] - 35),
            job["id"],
        ))
        used.add(job["original"]["primitive"])
        controls.append({**job, "seconds": min(job["seconds"], PILOT_CAP_SECONDS)})
    return controls


def _elapsed(row):
    timing = row["timing"]
    if row["status"] in {"optimum", "unsat"}:
        return timing["proof_time_seconds"]
    if row["status"] == "sat":
        return timing["time_to_first_solution_seconds"]
    return None


def _answer(row):
    value = None
    if row["status"] == "optimum":
        value = row["verification"]["witness"]["objective"]
    return row["status"], value


def _overlap(rows):
    starts = [datetime.fromisoformat(row["timing"]["solver_launch_utc"]).timestamp() for row in rows]
    times = [row["timing"]["wall_time_seconds"] for row in rows]
    ends = [start + duration for start, duration in zip(starts, times, strict=True)]
    return max(0, min(ends) - max(starts)) / min(times)


def qualify(trial_worker, baseline, jobs, output):
    """Return a reproducible pass/fail record and leave all pilot results on disk."""
    target = output / "socket-qualification.json"
    if target.is_file():
        import json

        return json.loads(target.read_text())
    started = datetime.now(timezone.utc)
    history = output / "socket-qualification" / started.strftime("%Y%m%dT%H%M%S.%fZ")
    result = {
        "passed": False, "started_at": started.isoformat(),
        "median_tolerance": MEDIAN_TOLERANCE, "individual_tolerance": TRIAL_TOLERANCE,
        "required_overlap": 0.8, "repeats": REPEATS, "controls": [], "failures": [],
    }
    try:
        check_topology()
        controls = choose_controls(jobs)
        context = multiprocessing.get_context("spawn")
        with context.Manager() as manager, ProcessPoolExecutor(max_workers=2, mp_context=context) as pool:
            for job in controls:
                samples = []
                ratios = defaultdict(list)
                reference = None
                for repeat in range(REPEATS):
                    directory = history / f'{job["cores"]:02}c' / f"repeat-{repeat+1}"
                    first, last = LANES if repeat % 2 == 0 else LANES[::-1]
                    solo_first = pool.submit(trial_worker, job, baseline, directory / f"solo-{first[1]}",
                                             first, "qualification-solo").result()
                    gate = manager.Barrier(2, timeout=90)
                    futures = [pool.submit(trial_worker, job, baseline,
                                           directory / f"paired-{lane[1]}", lane, "qualification-paired", gate)
                               for lane in LANES]
                    paired = [future.result() for future in futures]
                    solo_last = pool.submit(trial_worker, job, baseline, directory / f"solo-{last[1]}",
                                            last, "qualification-solo").result()
                    solo = [solo_first, solo_last] if first[1] == 0 else [solo_last, solo_first]
                    samples.append({"repeat": repeat + 1, "solo_first_node": first[1],
                                    "solo": solo, "paired": paired})
                    rows = solo + paired
                    elapsed = [_elapsed(row) for row in rows]
                    answers = {_answer(row) for row in rows}
                    if reference is None and len(answers) == 1:
                        reference = next(iter(answers))
                    if any(t is None or t < 1 for t in elapsed) or answers != {reference}:
                        result["failures"].append(f'{job["cores"]} cores repeat {repeat+1}: '
                                                  "inconclusive, sub-second, or inconsistent result")
                        continue
                    overlap = _overlap(paired)
                    samples[-1]["overlap_fraction"] = overlap
                    if overlap < 0.8:
                        result["failures"].append(f'{job["cores"]} cores repeat {repeat+1}: overlap below 80%')
                    solo0, solo1, paired0, paired1 = elapsed
                    ratios["socket_0_paired_to_solo"].append(paired0 / solo0)
                    ratios["socket_1_paired_to_solo"].append(paired1 / solo1)
                    ratios["socket_1_to_socket_0_solo"].append(solo1 / solo0)
                summaries = {}
                for name, values in ratios.items():
                    middle = median(values)
                    summaries[name] = {"ratios": values, "median": middle}
                    if abs(middle - 1) > MEDIAN_TOLERANCE or any(abs(value - 1) > TRIAL_TOLERANCE for value in values):
                        result["failures"].append(f'{job["cores"]} cores: {name} exceeded the agreement tolerance')
                result["controls"].append({
                    "case": job["original"]["provenance"]["source_case"], "cores": job["cores"],
                    "input_sha256": job["input_sha256"], "samples": samples, "comparisons": summaries,
                })
    except (ArithmeticError, KeyError, OSError, RuntimeError, ValueError) as exc:
        result["failures"].append(f"{type(exc).__name__}: {exc}")
    result["passed"] = len(result["controls"]) == 3 and not result["failures"]
    temporary = target.with_suffix(".tmp")
    write_json(temporary, result)
    temporary.replace(target)
    return result


def distribute_by_budget(jobs, configurations):
    """Keep all seeds and strategies of a case on one socket, balancing cap totals."""
    cases = defaultdict(list)
    for job in jobs:
        cases[job["id"]].append(job)
    assigned = [[], []]
    budget = [0, 0]
    for _, group in sorted(cases.items(), key=lambda pair: (-sum(j["seconds"] for j in pair[1]), pair[0])):
        index = min(range(2), key=budget.__getitem__)
        assigned[index].extend(group)
        budget[index] += sum(job["seconds"] for job in group) * configurations
    for lane in assigned:
        lane.sort(key=lambda job: (job["id"], job["seed"]))
    return assigned, budget
