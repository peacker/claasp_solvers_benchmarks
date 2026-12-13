"""Replay the published and current bare-metal Gurobi inputs under fixed strategy variants."""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import multiprocessing
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from statistics import mean
from types import SimpleNamespace

from scripts.replay.bare_metal import STATUS, read_lp, refresh_records
from scripts.verify_trail import verify_trial
from scripts.metadata import BARE_METAL_PLATFORM, BARE_METAL_RUNNER, annotate_bare_metal, machine_metadata
from scripts.execution.peak_memory import collect_peak_memory
from scripts.results import load_result_records, summarize, write_json
from scripts.execution.solver_config import native_gurobi, parse_solver_configurations
from scripts.execution.socket_qualification import LANES, bind_lane, distribute_by_budget, qualify

CAMPAIGN = "gurobi_strategy_sweep"
CONFIGURATIONS = parse_solver_configurations({"gurobi": [
    {"name": "default", "options": {}},
    {"name": "feasibility_focus", "options": {"MIPFocus": 1}},
    {"name": "optimality_focus", "options": {"MIPFocus": 2}},
    {"name": "bound_focus", "options": {"MIPFocus": 3}},
    {"name": "aggressive_presolve_cuts", "options": {"Presolve": 2, "Cuts": 2}},
    {"name": "optimality_aggressive", "options": {"MIPFocus": 2, "Presolve": 2, "Cuts": 2}},
]}, {"gurobi"})["gurobi"]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def inventory(base, published, batch, include_batch):
    sources = {
        "craft08_baseline": base / "suite-v1/runs/craft-08-full",
        "pilot": base / "suite-v1/runs/pilot-v5",
        "bare_metal_followup": base / "suite-v1/runs/claasp-v5-campaign/followup",
        "linear_calibration": base / "linear-calibration-v5/runs",
    }
    records = load_result_records(published)
    if include_batch:
        full = load_result_records(batch / "runs/results.jsonl")
        if len(full) != 270 or len({(r["benchmark_id"], r["execution"]["solver"], r["execution"]["repeat"])
                                   for r in full}) != 270:
            raise ValueError("the current campaign has not recorded all 270 unique trials")
        if sum(row["execution"]["solver"] == "gurobi" for row in full) != 54:
            raise ValueError("the current campaign has not recorded all 54 Gurobi trials")
        records += full
        sources["trail_comparison_01"] = batch / "runs"
    candidates = [row for row in records if row["execution"]["solver"] == "gurobi"
                  and row["campaign"] in sources]
    jobs = {}
    for row in candidates:
        run = row["execution"]
        cores, repeat = run["num_threads"], run["repeat"]
        campaign = row["campaign"]
        case = row["benchmark_id"]
        root = sources[campaign]
        folder = root / (f"{cores:02d}c-r{repeat}-gurobi" if campaign == "craft08_baseline"
                         else f"{case}/gurobi-{cores:02d}c-r{repeat}")
        raw = json.loads((folder / "gurobi/config.json").read_text())
        source = Path(raw["source"])
        # Replay the actual input, including a materialized threshold or fixed masks.
        if not source.is_relative_to(base) or digest(source) != raw["sha256"]:
            raise ValueError(f"original LP changed for {case} on {cores} cores")
        expected = row["provenance"].get("input_sha256", row["provenance"].get("staged_input_sha256"))
        if expected and expected != raw["sha256"]:
            raise ValueError(f"saved LP does not match the original result for {case}")
        baseline = dict(arg.split("=", 1) for arg in raw["command"] if "=" in arg and
                        arg.split("=", 1)[0] in {"Threads", "TimeLimit", "Seed", "MIPGap", "MIPGapAbs",
                                                  "FeasibilityTol", "IntFeasTol"})
        if (baseline["Threads"] != str(cores) or raw["cpu_affinity"] != list(range(cores))
                or baseline["MIPGap"] != "0" or baseline["MIPGapAbs"] != "0"
                or baseline["FeasibilityTol"] != "1e-7" or baseline["IntFeasTol"] != "1e-7"):
            raise ValueError(f"original fixed settings do not match the native harness for {case}")
        if not 1 <= cores <= 8:
            raise ValueError(f"unsupported core budget for Gurobi: {cores}")
        seconds, seed = int(baseline["TimeLimit"]), int(baseline["Seed"])
        case_key = (raw["sha256"], raw["solver_sha256"], cores, seconds, row["goal"], row["analysis"])
        case_id = "sweep_" + sha256(json.dumps(case_key).encode()).hexdigest()[:20]
        job = jobs.setdefault((case_id, seed), {
            "id": case_id, "seed": seed, "seconds": seconds, "cores": cores,
            "source": str(source), "input_sha256": raw["sha256"], "solver_sha256": raw["solver_sha256"],
            "original": row, "references": [],
        })
        if row["status"] in {"optimum", "sat", "unsat"}:
            field = "time_to_first_solution_seconds" if row["status"] == "sat" else "proof_time_seconds"
            observed = row["timing"].get(field) or row["timing"].get("wall_time_seconds")
            if isinstance(observed, (int, float)) and observed > 0:
                job["control_seconds"] = observed
        job["references"].append({"id": case, "campaign": campaign, "repeat": repeat})
    ordered = sorted(jobs.values(), key=lambda job: (job["id"], job["seed"]))
    for job in ordered:
        same = [j["seed"] for j in ordered if j["id"] == job["id"]]
        job["repeat"] = same.index(job["seed"]) + 1
    return ordered, len(candidates)


def trial(job, configuration, output, lane=None, protocol="gurobi-strategy-serial", gate=None):
    from native_smoke import GUROBI_HOME

    cpu_start, numa_node = lane if lane else (0, None)
    if lane:
        bind_lane(job["cores"], lane)
    affinity = list(range(cpu_start, cpu_start + job["cores"]))

    folder = output / job["id"] / f'gurobi-{configuration.name}-{job["cores"]:02}c-r{job["repeat"]}'
    record_file = folder / "result.json"
    if record_file.is_file():
        previous = json.loads(record_file.read_text())
        if (previous["provenance"]["input_sha256"] != job["input_sha256"]
                or previous["solver_output"]["solver_parameters"] != configuration.options
                or previous["execution"]["seed"] != job["seed"]
                or previous["execution"]["protocol"] != protocol
                or previous["execution"]["affinity"] != affinity
                or previous["execution"]["timeout_seconds"] != job["seconds"]):
            raise ValueError(f"resume found different inputs in {folder}")
        return previous
    if folder.exists():
        folder.rename(folder.with_name(folder.name + ".interrupted-" + str(datetime.now().timestamp())))
    folder.mkdir(parents=True)
    origin = job["original"]
    source = Path(job["source"])
    if digest(source) != job["input_sha256"] or digest(GUROBI_HOME / "bin/gurobi_cl") != job["solver_sha256"]:
        raise ValueError("original model or solver binary changed after inventory")
    started = now()
    model = read_lp(source)
    args = SimpleNamespace(cores=job["cores"], seed=job["seed"], seconds=job["seconds"], cpu_start=cpu_start)
    error = None
    launched = None
    try:
        if gate:
            gate.wait()
        launched = now()
        run = native_gurobi(source, folder, model, args, configuration)
        witness = run.get("witness")
        feasibility = origin["goal"] == "decide_weight_threshold"
        status = STATUS.get(run["status"], "error")
        if witness and witness.get("valid"):
            # The original staged relations are verified exactly by the LP checker.
            # Recompute semantic trail weights where the v5 word-graph models are available.
            if origin["campaign"] in {"linear_calibration", "trail_comparison_01"}:
                witness = verify_trial(origin["parameters"], folder, "gurobi", witness, origin["analysis"])
            if feasibility:
                status = "sat"
        elif status == "optimum":
            raise ValueError("no valid optimum witness")
        bound = None if feasibility else run.get("final_lower_bound")
        if feasibility and status == "sat" and witness["objective"] > origin["parameters"]["weight_limit"] + 1e-6:
            raise ValueError("valid assignment exceeds the original decision threshold")
        conclusive = {"optimum", "sat", "unsat"}
        if status in conclusive and origin["status"] in conclusive and status != origin["status"]:
            raise ValueError("conclusive result disagrees with the original run")
        if status == origin["status"] == "optimum" and abs(
            witness["objective"] - origin["verification"]["witness"]["objective"]
        ) > 1e-6:
            raise ValueError("optimum disagrees with the original run")
        if status == "optimum" and (bound is None or abs(witness["objective"] - bound) > 1e-6):
            raise ValueError("claimed optimum disagrees with the reported lower bound")
        if status == "error":
            error = f'Gurobi status {run["status"]}, exit code {run["exit_code"]}'
    except (ArithmeticError, AssertionError, KeyError, OSError, RuntimeError, ValueError) as exc:
        run, witness, status, bound = {"status": "runner_error"}, None, "error", None
        error = f"{type(exc).__name__}: {exc}"
    seconds = run.get("wall_seconds")
    first = run.get("first_incumbent_observed_wall_seconds")
    name = origin["provenance"]["source_case"]
    row = {key: origin[key] for key in ("schema_version", "primitive", "primitive_family", "analysis",
                                       "goal", "model_family", "parameters", "claasp")}
    row.update({
        "benchmark_id": job["id"], "tier": origin["tier"], "campaign": CAMPAIGN,
        "status": status, "created_at": now(), "started_at": started, "error": error,
        "execution": {
            "runner": BARE_METAL_RUNNER, "host": BARE_METAL_PLATFORM, "solver": "gurobi",
            "machine": machine_metadata(), "num_threads": job["cores"], "affinity": affinity,
            "numa_memory_node": numa_node,
            "repeat": job["repeat"], "seed": job["seed"], "timeout_seconds": job["seconds"],
            "solver_configuration": configuration.name, "protocol": protocol,
        },
        "solver": {"name": "gurobi", "version": "11.0.0"},
        "solver_output": {"solver_version": "11.0.0", "solver_sha256": job["solver_sha256"],
                          "solver_parameters": configuration.options},
        "timing": {"wall_time_seconds": seconds, "solve_time_seconds": run.get("solver_seconds"),
                   "solver_launch_utc": launched,
                   "proof_time_seconds": seconds if status in {"optimum", "unsat"} else None,
                   "time_to_first_solution_seconds": (first if first is not None else seconds) if status == "sat" else first},
        "resources": collect_peak_memory(folder, "gurobi", job["cores"]),
        "provenance": {"source_case": name, "input_sha256": job["input_sha256"], "replayed_runs": job["references"]},
        "verification": {"witness": witness, "lower_bound": bound, "solver_status": run["status"], "error": error},
    })
    annotate_bare_metal(row)
    temporary = record_file.with_suffix(".tmp")
    write_json(temporary, row)
    temporary.replace(record_file)
    return row


def score(row):
    # PAR2 normalized by each original cap. Status is evaluated before runtime.
    if row["status"] in {"optimum", "sat", "unsat"}:
        field = "time_to_first_solution_seconds" if row["status"] == "sat" else "proof_time_seconds"
        return min(1, row["timing"][field] / row["execution"]["timeout_seconds"])
    return 2


def report(records, output):
    pairs = defaultdict(dict)
    for row in records:
        pairs[(row["benchmark_id"], row["execution"]["seed"])][row["execution"]["solver_configuration"]] = row
    names = {config.name for config in CONFIGURATIONS}
    groups = defaultdict(list)
    cases = defaultdict(list)
    conflicts = []
    for key, rows in sorted(pairs.items()):
        if rows.keys() != names:
            continue
        reference = rows["default"]
        done = [row for row in rows.values() if row["status"] in {"optimum", "sat", "unsat"}]
        if len({row["status"] for row in done}) > 1 or len({
            row["verification"]["witness"]["objective"] for row in done if row["status"] == "optimum"
        }) > 1:
            conflicts.append(key)
            continue
        cases[reference["benchmark_id"]].append(rows)
        groups["All screened settings"].append(rows)
        groups[f'{reference["goal"]} / {reference["analysis"]}'].append(rows)
        groups[f'{reference["goal"]} / {reference["analysis"]} / {reference["primitive_family"]}'].append(rows)
        groups[f'{reference["goal"]} / {reference["analysis"]} / {reference["primitive"]} / '
               f'{reference["execution"]["num_threads"]} cores'].append(rows)

    plan = json.loads((output / "plan.json").read_text()) if (output / "plan.json").is_file() else {}
    lines = ["# Gurobi strategy sweep", "",
             f"Execution mode: {plan.get('mode', 'serial')}. "
             f"{len(records)} trials recorded. Conflicting paired results excluded: {len(conflicts)}.", "",
             "Scores use time to a conclusive result divided by the original time cap. Timeouts and errors receive "
             "a penalty of 2. Winners are ranked by completion count and then average score. A single-case or single-seed "
             "result describes only the tested setting. The same seed and limits are used for every configuration in each pair.", ""]
    for group, items in groups.items():
        by_configuration = []
        for name in names:
            values = [item[name] for item in items]
            conclusive = sum(row["status"] in {"optimum", "sat", "unsat"} for row in values)
            wins = sum(score(item[name]) < score(item["default"]) for item in items)
            losses = sum(score(item[name]) > score(item["default"]) for item in items)
            errors = sum(row["status"] == "error" for row in values)
            by_configuration.append((-conclusive, mean(map(score, values)), name, wins, losses, errors))
        lines += [f"## {group} ({len(items)} matched pairs)", "",
                  "| Configuration | Conclusive | Normalized PAR2 | Faster than default | Slower than default | Errors |",
                  "|---|---:|---:|---:|---:|---:|"]
        for completed, par2, name, wins, losses, errors in sorted(by_configuration):
            lines.append(f"| {name} | {-completed} | {par2:.3f} | {wins} | {losses} | {errors} |")
        lines.append("")
    if cases:
        lines += ["## Best configuration by case setting", "",
                  "| Source case | Analysis | Goal | Cores | Cap (s) | Seeds | Best configurations |",
                  "|---|---|---|---:|---:|---:|---|"]
        for items in cases.values():
            reference = items[0]["default"]
            ranked = {
                name: (-sum(item[name]["status"] in {"optimum", "sat", "unsat"} for item in items),
                       mean(score(item[name]) for item in items)) for name in names
            }
            best = min(ranked.values())
            options = ", ".join(sorted(name for name, value in ranked.items() if value == best))
            run = reference["execution"]
            source = reference["provenance"]["source_case"]
            lines.append(f'| {source} | {reference["analysis"]} | {reference["goal"]} | '
                         f'{run["num_threads"]} | {run["timeout_seconds"]} | {len(items)} | {options} |')
        lines.append("")
    if conflicts:
        lines += ["## Conflicting results", "", *[f"- {case}, seed {seed}" for case, seed in conflicts]]
    temp = output / "report.tmp"
    temp.write_text("\n".join(lines) + "\n")
    temp.replace(output / "report.md")


def ordered_configurations(job):
    configurations = list(CONFIGURATIONS)
    Random(f'{job["id"]}:{job["seed"]}').shuffle(configurations)
    return configurations


def run_serial(jobs, output):
    for job in jobs:
        for config in ordered_configurations(job):
            yield trial(job, config, output)


def run_parallel(assignments, output):
    context = multiprocessing.get_context("spawn")
    with (ProcessPoolExecutor(max_workers=1, mp_context=context) as first,
          ProcessPoolExecutor(max_workers=1, mp_context=context) as second):
        pending = []
        for executor, lane, jobs in zip((first, second), LANES, assignments, strict=True):
            for job in jobs:
                for config in ordered_configurations(job):
                    pending.append(executor.submit(trial, job, config, output, lane,
                                                   "gurobi-strategy-two-socket"))
        for future in as_completed(pending):
            yield future.result()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("published", type=Path)
    parser.add_argument("batch", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--inventory-only", action="store_true")
    parser.add_argument("--qualify-parallel", action="store_true", help="use two sockets only if timing controls pass")
    args = parser.parse_args()
    jobs, count = inventory(args.base.resolve(), args.published, args.batch, not args.inventory_only)
    budget = sum(job["seconds"] for job in jobs) * len(CONFIGURATIONS)
    print(f"{count} source runs, {len(jobs)} distinct model/core/cap/seed settings, "
          f"{len(jobs) * len(CONFIGURATIONS)} trials, {budget} s serial solver budget", flush=True)
    if args.inventory_only:
        return
    args.output.mkdir(parents=True, exist_ok=True)
    parallel = False
    if args.qualify_parallel:
        print("Starting matched socket timing controls", flush=True)
        decision = qualify(trial, CONFIGURATIONS[0], jobs, args.output)
        parallel = decision["passed"]
        print(f"Socket timing controls {'passed' if parallel else 'did not pass'}", flush=True)
    mode = "two-socket" if parallel else "serial"
    assignments, socket_budgets = distribute_by_budget(jobs, len(CONFIGURATIONS))
    wall_budget = max(socket_budgets) if parallel else budget
    print(f"{mode} mode, {wall_budget} s of allotted solver wall time", flush=True)
    write_json(args.output / "plan.json", {
        "configurations": {c.name: c.options for c in CONFIGURATIONS}, "source_runs": count,
        "jobs": jobs, "mode": mode, "wall_budget_seconds": wall_budget,
        "socket_budgets_seconds": socket_budgets if parallel else None,
    })
    records = []
    source = run_parallel(assignments, args.output) if parallel else run_serial(jobs, args.output)
    for row in source:
        records.append(row)
        refresh_records(records, args.output, summarize, write_json)
        report(records, args.output)
        print(row["benchmark_id"], row["execution"]["solver_configuration"], row["status"],
              row["timing"]["wall_time_seconds"], flush=True)
    (args.output / "FINISHED").write_text(now() + "\n")


if __name__ == "__main__":
    main()
