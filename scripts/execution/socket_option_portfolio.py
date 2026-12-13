"""Run socket-pinned portfolios and assess cross-socket timing interference."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import selectors
import signal
from statistics import median
import subprocess
import sys
from threading import Barrier
import time

from scripts.execution.known_answer import KnownAnswer
from scripts.execution.option_screen import OPTIONS, collect_answer, now, solver_command, write_json
from scripts.execution.socket_qualification import MEDIAN_TOLERANCE, TRIAL_TOLERANCE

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


def topology(background_cpu, cores):
    packages = {0: {}, 1: {}}
    for cpu in sorted(os.sched_getaffinity(0)):
        path = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        package = int((path / "physical_package_id").read_text())
        core = int((path / "core_id").read_text())
        if package in packages:
            packages[package].setdefault(core, []).append(cpu)
    socket1 = [threads[0] for threads in packages[1].values()][:cores]
    occupied = next((key for key, cpus in packages[0].items() if background_cpu in cpus), None)
    if occupied is None or len(packages[0]) < 2 or len(socket1) != cores:
        raise ValueError("portfolio requires the reserved socket-0 CPU, a distinct companion core, and socket-1 workers")
    companion = next(cpus[0] for key, cpus in reversed(packages[0].items()) if key != occupied)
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


def worker_commands(solver, binary, config, seed, count, source):
    return [solver_command(solver, binary, OPTIONS[solver][config], worker_seed, source)
            for worker_seed in range(seed, seed + count)]


def portfolio(solver, binary, source, config, seed, cpus, seconds, directory, paired_barrier=None):
    directory.mkdir(parents=True)
    gate_read, gate_write = os.pipe()
    ready_read, ready_write = os.pipe()
    workers = []
    commands = worker_commands(solver, binary, config, seed, len(cpus), source)
    peak = 0
    winner = None
    try:
        for slot, (cpu, cmd) in enumerate(zip(cpus, commands, strict=True)):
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
    row = {**answer, "seed": seed, "configuration": config, "affinity": cpus,
           "cores": len(cpus), "timeout_seconds": seconds,
           "started_at": started_at, "wall_seconds": elapsed, "winner": winner,
           "sampled_peak_rss_kib": peak or None, "worker_commands": commands,
           "worker_exit_codes": [worker.returncode for worker in workers]}
    write_json(directory / "result.json", row)
    return row, start


def check_cross_socket_timing(root, solver, binary, source, settings, cpus, companion):
    """Compare solo and concurrent control timings before running the portfolio."""
    # Keep the evidence paths used by existing campaign records and sync tools.
    directory = root / "qualification"
    expected = KnownAnswer(settings["expected_status"], settings["objective"])
    rows = []
    for repeat, seed in enumerate(settings["seeds"], 1):
        def run(name, lane, barrier=None):
            return portfolio(solver, binary, source, "default", seed, lane, settings["timeout_seconds"],
                             directory / str(repeat) / name, barrier)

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
        good = all(expected.matches(row["status"], row["objective"])
                   and row["wall_seconds"] >= 1 for row in (solo, pair, solo_load, load))
        ratio = span / solo["wall_seconds"]
        companion_ratio = load["wall_seconds"] / solo_load["wall_seconds"]
        rows.append({"repeat": repeat, "seed": seed, "solo": solo, "concurrent": pair, "companion": load,
                     "solo_companion": solo_load, "overlap": overlap, "ratio": ratio,
                     "companion_ratio": companion_ratio, "valid": good})
        print("cross-socket timing check", repeat, round(solo["wall_seconds"], 3), round(span, 3),
              round(companion_ratio, 3), round(overlap, 3), flush=True)
    report = cross_socket_timing_report(rows, cpus, companion, settings["background_cpu"])
    write_json(root / "qualification.json", report)
    return report


def cross_socket_timing_report(rows, cpus, companion, background_cpu):
    mid = median(row["ratio"] for row in rows)
    companion_mid = median(row["companion_ratio"] for row in rows)
    passed = all(abs(ratio - 1) <= MEDIAN_TOLERANCE for ratio in (mid, companion_mid)) and all(
        row["valid"] and row["overlap"] >= .8
        and all(abs(row[key] - 1) <= TRIAL_TOLERANCE for key in ("ratio", "companion_ratio"))
        for row in rows
    )
    return {"passed": passed, "median_ratio": mid, "companion_median_ratio": companion_mid,
            "rows": rows, "socket1": cpus, "socket0_companion": companion,
            "median_tolerance": MEDIAN_TOLERANCE, "trial_tolerance": TRIAL_TOLERANCE,
            "required_overlap": .8, "baseline_background_cpu": background_cpu}
