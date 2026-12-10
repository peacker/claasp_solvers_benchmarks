"""Qualify concurrent socket use and run an approved 32-worker option panel."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
import random
import selectors
import signal
from statistics import median
import subprocess
import sys
from threading import Barrier
import time

from .option_screen import OPTIONS, SEEDS, cases_suffix, collect_answer, now, sha256_file, solver_command, write_json
from .socket_qualification import MEDIAN_TOLERANCE, TRIAL_TOLERANCE

WORKER = """
import os, sys
cpu, gate, ready = map(int, sys.argv[1:4])
os.sched_setaffinity(0, {cpu})
if os.sched_getaffinity(0) != {cpu}:
    raise RuntimeError("worker affinity mismatch")
os.write(ready, b"R")
os.close(ready)
os.read(gate, 1)
os.close(gate)
os.execv(sys.argv[4], sys.argv[4:])
"""

FINALS = {"kissat": {10, 20}, "open-wbo": {20, 30}}


def topology():
    packages = {0: {}, 1: {}}
    for cpu in sorted(os.sched_getaffinity(0)):
        path = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        package = int((path / "physical_package_id").read_text())
        core = int((path / "core_id").read_text())
        packages[package].setdefault(core, []).append(cpu)
    socket1 = [threads[0] for threads in packages[1].values()][:32]
    occupied = next(key for key, cpus in packages[0].items() if 20 in cpus)
    companion = next(cpus[0] for key, cpus in reversed(packages[0].items()) if key != occupied)
    if len(socket1) != 32:
        raise ValueError("socket 1 lacks 32 distinct allowed cores")
    return socket1, companion


def read_rss(workers):
    rss = 0
    for worker in workers:
        entry = Path(f"/proc/{worker.pid}/status")
        try:
            lines = entry.read_text().splitlines()
        except FileNotFoundError:
            continue
        rss += next((int(s.split()[1]) for s in lines if s.startswith("VmRSS:")), 0)
    return rss


def stop(workers):
    for worker in workers:
        if worker.poll() is None:
            try:
                os.killpg(worker.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + .5
    for worker in workers:
        try:
            worker.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            worker.wait()


def wait_ready(fd, count):
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        deadline = time.monotonic() + 20
        while count:
            if not selector.select(max(0, deadline - time.monotonic())):
                raise RuntimeError("portfolio workers did not reach the start barrier")
            data = os.read(fd, count)
            if not data:
                raise RuntimeError("a worker exited before the start barrier")
            count -= len(data)


def portfolio(root, solver, case, config, seed, cpus, seconds, directory, paired_barrier=None):
    source = root / "models" / f"{case['id']}.{cases_suffix(solver)}"
    binary = root / "bin" / solver
    directory.mkdir(parents=True)
    gate_read, gate_write = os.pipe()
    ready_read, ready_write = os.pipe()
    workers, commands = [], []
    peak = 0
    winner = None
    try:
        for slot, cpu in enumerate(cpus):
            cmd = solver_command(solver, binary, OPTIONS[solver][config], seed + slot, source)
            commands.append(cmd)
            with (directory / f"worker-{slot:02}.log").open("w") as output:
                workers.append(subprocess.Popen(
                    [sys.executable, "-c", WORKER, str(cpu), str(gate_read), str(ready_write), *cmd],
                    stdout=output, stderr=subprocess.STDOUT, start_new_session=True,
                    pass_fds=(gate_read, ready_write),
                ))
        os.close(ready_write)
        ready_write = None
        wait_ready(ready_read, len(cpus))
        if paired_barrier is not None:
            paired_barrier.wait(timeout=30)
        started_at = now()
        start = time.monotonic()
        os.close(gate_write)
        gate_write = None
        sample_at = start + .2
        while True:
            instant = time.monotonic()
            for slot, worker in enumerate(workers):
                code = worker.poll()
                if code in FINALS[solver]:
                    winner = slot
                    break
                if code is not None:
                    raise RuntimeError(f"worker {slot} returned {code}; see {directory}")
            if winner is not None or instant - start >= seconds:
                elapsed = instant - start
                break
            if instant >= sample_at:
                peak = max(peak, read_rss(workers))
                sample_at = instant + .2
            time.sleep(.01)
    finally:
        stop(workers)
        for fd in (gate_read, gate_write, ready_read, ready_write):
            if fd is not None:
                os.close(fd)
    answer = {"status": "timeout", "objective": None, "bound": None,
              "witness_verified": False, "proof_verified": False}
    if winner is not None:
        log = (directory / f"worker-{winner:02}.log").read_text()
        answer = collect_answer(solver, source, log, workers[winner].returncode)
    expected = case.get("expected_status")
    if expected and answer["status"] not in {expected, "timeout"}:
        raise ValueError(f"{case['id']} returned {answer['status']} instead of {expected}")
    row = {**answer, "case": case["id"], "seed": seed, "configuration": config, "affinity": cpus,
           "cores": len(cpus), "timeout_seconds": seconds, "input_sha256": case["sha256"],
           "started_at": started_at, "wall_seconds": elapsed, "winner": winner,
           "sampled_peak_rss_kib": peak or None, "worker_commands": commands,
           "worker_exit_codes": [worker.returncode for worker in workers]}
    write_json(directory / "result.json", row)
    return row, start


def qualify(root, plan, cpus, companion):
    solver = plan["solver"]
    case = plan["control"]
    directory = root / "qualification"
    rows = []
    for repeat, seed in enumerate((257, 289, 321), 1):
        def run(name, lane, barrier=None):
            return portfolio(root, solver, case, "default", seed, lane, 120, directory / str(repeat) / name, barrier)

        if repeat % 2:
            solo, _ = run("socket1-solo", cpus)
        else:
            solo_load, _ = run("socket0-solo", [companion])
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            target = pool.submit(run, "socket1-concurrent", cpus, barrier)
            other = pool.submit(run, "socket0-control", [companion], barrier)
            pair, start = target.result()
            load, load_start = other.result()
        if repeat % 2:
            solo_load, _ = run("socket0-solo", [companion])
        else:
            solo, _ = run("socket1-solo", cpus)
        span = pair["wall_seconds"]
        overlap = max(0, min(start + span, load_start + load["wall_seconds"]) - max(start, load_start)) / span
        good = all(row["status"] == case["expected_status"] and row["objective"] == case.get("objective")
                   and row["wall_seconds"] >= 1 for row in (solo, pair, solo_load, load))
        ratio = span / solo["wall_seconds"]
        companion_ratio = load["wall_seconds"] / solo_load["wall_seconds"]
        rows.append({"repeat": repeat, "seed": seed, "solo": solo, "concurrent": pair, "companion": load,
                     "solo_companion": solo_load, "overlap": overlap, "ratio": ratio,
                     "companion_ratio": companion_ratio, "valid": good})
        print("qualification", repeat, round(solo["wall_seconds"], 3), round(span, 3),
              round(companion_ratio, 3), round(overlap, 3), flush=True)
    mid = median(row["ratio"] for row in rows)
    companion_mid = median(row["companion_ratio"] for row in rows)
    passed = all(abs(ratio - 1) <= MEDIAN_TOLERANCE for ratio in (mid, companion_mid)) and all(
        row["valid"] and row["overlap"] >= .8
        and all(abs(row[key] - 1) <= TRIAL_TOLERANCE for key in ("ratio", "companion_ratio"))
        for row in rows
    )
    report = {"passed": passed, "median_ratio": mid, "companion_median_ratio": companion_mid,
              "rows": rows, "socket1": cpus,
              "socket0_companion": companion, "median_tolerance": MEDIAN_TOLERANCE,
              "trial_tolerance": TRIAL_TOLERANCE, "required_overlap": .8,
              "baseline_background_cpu": 20}
    write_json(root / "qualification.json", report)
    return passed


def main(root):
    plan = json.loads((root / "plan.json").read_text())
    solver = plan["solver"]
    cpus, companion = topology()
    if os.getpriority(os.PRIO_PROCESS, 0) != 19:
        raise ValueError("launch with nice 19")
    if sha256_file(root / "bin" / solver) != plan["binary_sha256"]:
        raise ValueError("staged binary hash differs")
    for case in [plan["control"], *plan["cases"]]:
        source = root / "models" / f"{case['id']}.{cases_suffix(solver)}"
        if sha256_file(source) != case["sha256"]:
            raise ValueError(f"staged input hash differs for {case['id']}")
    write_json(root / "campaign.json", {**plan, "started_at": now(), "socket1": cpus, "cores": 32,
                                       "trials": len(plan["cases"]) * len(SEEDS) * len(plan["configurations"])})
    if not qualify(root, plan, cpus, companion):
        print("qualification failed; no portfolio benchmark trials started", flush=True)
        return
    rows = []
    rng = random.Random(1043)
    blocks = list(product(plan["cases"], SEEDS))
    rng.shuffle(blocks)
    for case, seed in blocks:
        configs = list(plan["configurations"])
        rng.shuffle(configs)
        for config in configs:
            result, _ = portfolio(root, solver, case, config, seed, cpus, 300,
                                  root / "runs" / case["id"] / str(seed) / config)
            rows.append(result)
            write_json(root / "checkpoint.json", {"finished": False, "results": rows})
            print(len(rows), case["id"], seed, config, result["status"], flush=True)
    write_json(root / "checkpoint.json", {"finished": True, "results": rows, "finished_at": now()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    main(parser.parse_args().root.resolve())
