#!/usr/bin/env python3
"""Audit synced option trials and produce dashboard records."""

import argparse
from collections import defaultdict
from itertools import product
import json
from pathlib import Path
import re
import random
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.claasp_bench.metadata import CONTAINER_PLATFORM
from scripts.claasp_bench.option_screen import (
    OPTIONS, SEEDS, cases_suffix, collect_answer, sha256_file, solver_command, trial_blocks,
)
from scripts.claasp_bench.results import load_result_records
from schemas.schema import validate_result

STATUS = {"optimal": "optimum", "feasible": "sat"}
VERSIONS = {"kissat": "4.0.4", "open-wbo": "MaxSAT Evaluation 2026"}


def result(campaign, case, trial, platform, source, reference):
    solver = campaign["solver"]
    config = trial["configuration"]
    status = trial["status"]
    model_family = "SAT" if solver == "kissat" else "MAXSAT"
    objective = trial["objective"]
    fields = case["parameters"]
    threshold = fields.get("weight_limit")
    expected = case.get("expected_status")
    benchmark = "_".join(
        (case["tier"], case["id"].replace("-", "_"), model_family.lower(), solver.replace("-", "_"),
         config.replace("-", "_"))
    )
    binary = Path(trial["command"][0])
    common = solver_command(solver, binary, OPTIONS[solver][config], trial["seed"], source)[1:-1]
    flags = [arg for arg in common if not arg.startswith(("--seed=", "-rnd-seed="))]
    verified_witness = trial["witness_verified"]
    item = {
        "schema_version": 1, "benchmark_id": case["manifest_id"], "benchmark_name": benchmark,
        "campaign": campaign.get("campaign", "solver_options_screen"),
        "tier": case["tier"], "primitive": case["primitive"], "primitive_family": case["primitive_family"],
        "goal": case["goal"], "analysis": case["analysis"], "model_family": model_family,
        "status": STATUS.get(status, status), "started_at": trial["started_at"], "parameters": fields,
        "execution": {"runner": "container", "solver": solver, "host": CONTAINER_PLATFORM,
                      "machine": platform, "protocol": "one-core-option-study",
                      "num_threads": 1, "observed_threads": 1, "affinity": trial["affinity"],
                      "timeout_seconds": trial["timeout_seconds"], "seed": trial["seed"],
                      "repeat": campaign.get("seeds", SEEDS).index(trial["seed"]) + 1,
                      "solver_configuration": config},
        "claasp": {"version": "5.0.0rc1", "revision": campaign["claasp_revision"]},
        "solver": {"name": solver, "version": VERSIONS[solver]},
        "solver_output": {"solver_version": VERSIONS[solver], "solver_sha256": campaign["binary_sha256"],
                          "solver_parameters": {"flags": flags} if flags else {}, "solver_options": common},
        "timing": {"wall_time_seconds": trial["wall_seconds"],
                   "time_to_first_solution_seconds": trial["wall_seconds"] if status == "sat" else None,
                   "proof_time_seconds": trial["wall_seconds"] if status in {"unsat", "optimal"} else None},
        "resources": {"process_peak_rss_kib": trial["peak_rss_bytes"] // 1024,
                      "peak_memory_method": trial["peak_memory_method"]},
        "provenance": {"source_case": case["id"], "input_sha256": case["sha256"],
                       "measurement_binary_sha256": campaign["timer_sha256"]},
        "verification": {"witness": {"valid": True, "objective": objective,
                                     "threshold_satisfied": status == "sat" and solver == "kissat"}
                         if verified_witness else None,
                         "threshold": threshold, "lower_bound": trial["bound"],
                         "solver_status": "infeasible" if status == "unsat" else status,
                         "independent_proof_verified": trial["proof_verified"],
                         "matches_held_out_reference": status == expected
                         if "reference" in case and status in {"sat", "unsat"} else None,
                         "matches_published_reference": reference},
    }
    validate_result(item)
    return item


def read_platform(folder, campaign):
    lines = (folder / "platform.txt").read_text()
    cpu = re.search(r"^Model name:\s+(.+)$", lines, flags=re.M)
    if cpu is None or cpu[1] != "AMD EPYC 7763 64-Core Processor":
        raise ValueError("unexpected CPU model")
    quota, period = map(int, (folder / "cpu.max").read_text().split())
    return {"cpu_model": cpu[1], "node": CONTAINER_PLATFORM, "platform": campaign["platform"],
            "cpu_quota": quota / period}


def audit(folder, models, references):
    campaign = json.loads((folder / "campaign.json").read_text())
    checkpoint = json.loads((folder / "checkpoint.json").read_text())
    solver = campaign["solver"]
    cases = {case["id"]: case for case in campaign["cases"]}
    configs = campaign.get("configurations", list(OPTIONS[solver]))
    trials = checkpoint["results"]
    seeds = campaign.get("seeds", SEEDS)
    expected = set(product(cases, seeds, configs))
    if checkpoint.get("termination") == "campaign_budget":
        if not campaign.get("budget_seconds") or not trials or len(trials) % len(configs):
            raise ValueError("budgeted campaign lacks a complete matched block")
        scheduled = trial_blocks(campaign, random.Random(983111))
        completed_blocks = scheduled[:len(trials) // len(configs)]
        expected = {(case["id"], seed, name) for case, seed in completed_blocks for name in configs}
    observed = {(trial["case"], trial["seed"], trial["configuration"]) for trial in trials}
    if (not checkpoint["finished"] or (folder / "job-exit").read_text().strip() != "0"
            or observed != expected or len(trials) != len(expected)):
        raise ValueError(f"{solver} campaign lacks a complete, unique trial grid")
    platform = read_platform(folder, campaign)
    sources = {key: models / f"{key}.{cases_suffix(solver)}" for key in cases}
    for key, source in sources.items():
        if sha256_file(source) != cases[key]["sha256"]:
            raise ValueError(f"{key}: staged model hash differs")
    conclusions = defaultdict(set)
    for trial in trials:
        case = cases[trial["case"]]
        source = sources[case["id"]]
        path = folder / "runs" / case["id"] / str(trial["seed"]) / trial["configuration"]
        if (json.loads((path / "result.json").read_text()) != trial or trial["input_sha256"] != case["sha256"]
                or trial["affinity"] != campaign["affinity"] or len(trial["affinity"]) != 1
                or trial["timeout_seconds"] != 300 or trial["peak_rss_bytes"] <= 0
                or int((path / "resources.txt").read_text().strip()) * 1024 != trial["peak_rss_bytes"]):
            raise ValueError(f"{path}: trial record, provenance or resource mismatch")
        if trial["status"] != "timeout":
            answer = collect_answer(solver, source, (path / "solver.log").read_text(), trial["exit_code"])
            if any(trial[key] != value for key, value in answer.items()):
                raise ValueError(f"{path}: replay differs from checkpoint")
            conclusions[case["id"]].add((trial["status"], trial["objective"]))
        comparable = references[case["manifest_id"]]
        related = {row["status"] for row in comparable if row["status"] in {"sat", "unsat"}}
        optima = {row["verification"]["lower_bound"] for row in comparable if row["status"] == "optimum"}
        status = trial["status"]
        if "reference" in case and status in {"sat", "unsat"} and status != case["expected_status"]:
            raise ValueError(f"{case['id']}: decision disagrees with the held-out reference")
        match = None
        if status in {"sat", "unsat"} and related:
            match = related == {status}
        if status == "optimal" and optima:
            match = optima == {trial["objective"]}
        if match is False or len(conclusions[case["id"]]) > 1:
            raise ValueError(f"{case['id']}: conclusive results disagree")
        yield result(campaign, case, trial, platform, source, match)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("runs", "model_root", "destination"):
        parser.add_argument(option, type=Path)
    parser.add_argument("--solver", choices=VERSIONS, action="append",
                        help="Import a completed solver panel. By default, import both.")
    args = parser.parse_args()
    reference = defaultdict(list)
    for row in load_result_records(REPO / "results/verified"):
        if row["execution"]["runner"] == "bare_metal":
            reference[row["benchmark_id"]].append(row)
    rows = [row for solver in dict.fromkeys(args.solver or VERSIONS) for row in audit(args.runs / solver,
            args.model_root / solver / "models", reference)]
    args.destination.write_text("".join(json.dumps(row, sort_keys=True, allow_nan=False) + "\n" for row in rows))
    print(f"Wrote {len(rows)} audited records")
