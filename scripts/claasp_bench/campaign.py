"""Expand, run, and reproduce trials from a committed campaign manifest."""

import argparse
import json
import os
from pathlib import Path
from shlex import join
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import uuid

from schemas.campaign import SERVERS, expand_campaign, read_case, stable_id
from .linear_calibration import build_relation
from .maxsat import write_wcnf
from .metadata import machine_metadata
from .option_screen import OPTIONS, cases_suffix, now, run_trial, sha256_file, solver_command
from .results import append_jsonl

REPO = Path(__file__).resolve().parents[2]
CLAASP_URL = "https://github.com/Crypto-TII/claasp"
REPO_URL = "https://github.com/peacker/claasp_solvers_benchmarks"
CLI = ["python3", "-m", "scripts.claasp_bench.campaign"]
ROUTES = {
    "kissat": ("decide_weight_threshold", "SAT"),
    "open-wbo": ("minimize_trail_weight", "MAXSAT"),
}


def revision(root):
    return subprocess.check_output(["git", "-c", f"safe.directory={root}", "-C", str(root),
                                    "rev-parse", "HEAD"], text=True).strip()


def generate_input(case, spec, solver, destination):
    model, relation = build_relation(case.parameters, case.analysis)
    if destination.exists():
        raise ValueError(f"output already exists: {destination}")
    with TemporaryDirectory() as tmp:
        cnf = destination if solver == "kissat" else Path(tmp) / "model.cnf"
        with cnf.open("x") as stream:
            print("p cnf", len(relation.variables), len(relation.assertions), file=stream)
            for clause in relation.assertions:
                print(*clause, 0, file=stream)
        if solver == "open-wbo":
            if model._probability_bits or not model._weight_names:
                raise ValueError("MaxSAT route requires an exact integral Boolean objective")
            positions = {name: i for i, name in enumerate(relation.variables, 1)}
            write_wcnf(cnf, [positions[name] for name in model._weight_names], destination)
    digest = sha256_file(destination)
    expected = spec.get("input_sha256")
    if isinstance(expected, dict):
        expected = expected.get("model." + cases_suffix(solver))
    if expected and digest != expected:
        raise ValueError(f"{case.id}: generated solver input differs from the frozen hash")
    return digest


def add_claasp(source, expected):
    if revision(source.resolve()) != expected:
        raise ValueError(f"CLAASP checkout must be at {expected}")
    changed = subprocess.run(["git", "-c", f"safe.directory={source.resolve()}", "-C", str(source),
                              "diff", "--quiet", "HEAD", "--", "src/claasp"], check=False)
    if changed.returncode:
        raise ValueError("CLAASP tracked source has local changes")
    sys.path.insert(0, str(source.resolve() / "src"))


def unavailable(trial, case, binary):
    solver = trial["solver"]
    engine = solver["engine"]
    if engine not in ROUTES:
        return "solver has no declarative adapter"
    if solver["configuration"] not in OPTIONS[engine]:
        return "configuration has no declarative adapter"
    variant = case.parameters.get("variant")
    supported_relation = variant in {"present-80", "simon-32-64", "des", "ascon"} or (
        variant == "speck-32-64" and case.analysis == "differential"
    )
    if case.goal != ROUTES[engine][0] or case.analysis not in {"linear", "differential"} or not supported_relation:
        return "case relation or task has no adapter for this solver"
    if trial["cores"] != 1:
        return "this adapter requires a one-core budget"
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


def recipe(path, ref, trial, digest, binary_digest, cpu):
    case_path = trial["case_path"]
    engine = trial["solver"]["engine"]
    version = trial["claasp_revision"]
    checkout = [
        join(["git", "checkout", "--detach", ref]),
        join(["git", "clone", CLAASP_URL, "claasp-source"]),
        join(["git", "-C", "claasp-source", "checkout", "--detach", version]),
    ]
    generate = join([*CLI, "generate", case_path, "model." + cases_suffix(engine),
                     "--solver", engine, "--claasp-source", "claasp-source", "--claasp-revision", version])
    verify = join([*CLI, "run", path, "--server", trial["server"], "--trial", trial["slot_id"],
                   "--claasp-source", "claasp-source", "--bin-dir", "bin", "--cpu", str(cpu), "--output", "replay"])
    model_name = "model." + cases_suffix(engine)
    checks = [join(["printf", "%s\\n", f"{checksum}  {filename}"]) + " | sha256sum -c -"
              for checksum, filename in ((binary_digest, f"bin/{engine}"), (digest, model_name))]
    return {
        "campaign_url": f"{REPO_URL}/blob/{ref}/{path}", "case_url": f"{REPO_URL}/blob/{ref}/{case_path}",
        "generator_url": f"{REPO_URL}/blob/{ref}/scripts/claasp_bench/campaign.py",
        "claasp_revision": version, "input_sha256": digest, "solver_sha256": binary_digest,
        "commands": [*checkout, generate, *checks, verify],
        "solver_argv": solver_command(engine, Path("bin") / engine,
                                      OPTIONS[engine][trial["solver"]["configuration"]], trial["seed"],
                                      Path("model." + cases_suffix(engine))),
    }


def run(args):
    path = args.path
    spec, trials = expand_campaign(REPO, path)
    ref = revision(REPO)
    manifest_path = (REPO / path).resolve().relative_to(REPO).as_posix()
    tracked = ["scripts", "schemas", manifest_path, *spec["cases"]]
    check = subprocess.run(["git", "-C", str(REPO), "diff", "--quiet", "HEAD", "--", *tracked], check=False)
    if check.returncode:
        raise ValueError("commit changes to the campaign, cases, and runner before recording a trial")
    subprocess.run(["git", "-C", str(REPO), "ls-files", "--error-unmatch", manifest_path, *spec["cases"]],
                   check=True, stdout=subprocess.DEVNULL)
    selected = [t for t in trials if t["server"] == args.server and args.trial in {None, t["slot_id"]}]
    if not selected:
        raise ValueError("no trials selected for this server")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True)
    binaries = args.bin_dir.resolve()
    machine = machine_metadata()
    runner, label = SERVERS[args.server]
    machine["node"] = label
    run_id = args.run_id or uuid.uuid4().hex
    allowed = sorted(os.sched_getaffinity(0))
    cpu = args.cpu if args.cpu is not None else allowed[0]
    if cpu not in allowed:
        raise ValueError("requested CPU is outside the available affinity")
    os.sched_setaffinity(0, {cpu})
    os.environ.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", LC_ALL="C")
    timer = Path("/usr/bin/time")
    if not timer.is_file():
        raise ValueError("GNU time is required")
    inputs, digests = {}, {}
    loaded = False
    for trial in selected:
        data, case = read_case(REPO, trial["case_path"])
        solver = trial["solver"]
        engine = solver["engine"]
        binary = binaries / engine
        reason = unavailable(trial, case, binary)
        measured = {}
        generation_seconds = None
        reproducible = None
        input_digest = None
        build_digest = None
        directory = args.output / "runs" / trial["slot_id"]
        if reason:
            status = "skipped"
        else:
            if not loaded:
                add_claasp(args.claasp_source, spec["claasp_revision"])
                loaded = True
            key = engine, solver["build"]
            if key not in digests:
                digests[key] = verify_build(engine, binary, solver["build"])
            build_digest = digests[key]
            input_key = case.id, engine
            if input_key not in inputs:
                start = time.monotonic()
                source = args.output / "inputs" / stable_id(input_key) / ("model." + cases_suffix(engine))
                source.parent.mkdir(parents=True)
                input_digest = generate_input(case, data, engine, source)
                generation_seconds = time.monotonic() - start
                inputs[input_key] = source, input_digest, generation_seconds
            source, input_digest, generation_seconds = inputs[input_key]
            command = solver_command(engine, binary, OPTIONS[engine][solver["configuration"]], trial["seed"], source)
            measured = run_trial(engine, command, source, directory, trial["timeout_seconds"], timer)
            status = {"optimal": "optimum", "infeasible": "unsat", "feasible": "sat"}.get(
                measured["status"], measured["status"])
            if case.execution.expected_status and status not in {case.execution.expected_status, "timeout"}:
                raise ValueError(f"{case.id}: result disagrees with reference status")
            if status == "optimum" and "reference_optimum" in data and measured["objective"] != data["reference_optimum"]:
                raise ValueError(f"{case.id}: result disagrees with reference optimum")
            reproducible = recipe(manifest_path, ref, trial, input_digest, build_digest, cpu)
        value = measured.get("objective")
        checked = measured.get("witness_verified", False)
        result = {
            "schema_version": 1, "campaign": spec["id"], "benchmark_id": case.id,
            "trial_id": stable_id([ref, manifest_path, run_id, trial["slot_id"]]),
            "settings_id": trial["settings_id"], "campaign_revision": ref, "campaign_path": manifest_path,
            "campaign_run_id": run_id, "trial_slot": trial["slot_id"],
            "primitive": case.primitive, "primitive_family": case.primitive_family,
            "goal": case.goal, "analysis": case.analysis, "tier": case.tier, "parameters": case.parameters,
            "status": status, "started_at": measured.get("started_at") or now(),
            "model_family": ROUTES.get(engine, (None, None))[1],
            "execution": {"runner": runner, "host": label, "machine": machine, "server_profile": args.server,
                          "solver": engine, "solver_configuration": solver["configuration"], "num_threads": trial["cores"],
                          "observed_threads": 1 if measured else None, "affinity": [cpu] if measured else [],
                          "timeout_seconds": trial["timeout_seconds"], "repeat": trial["attempt"], "seed": trial["seed"]},
            "timing": {"wall_time_seconds": measured.get("wall_seconds"),
                       "build_time_seconds": generation_seconds,
                       "proof_time_seconds": measured.get("wall_seconds") if status in {"optimum", "unsat"} else None},
            "resources": {"process_peak_rss_kib": measured["peak_rss_bytes"] // 1024
                          if measured.get("peak_rss_bytes") else None},
            "claasp": {"version": "5.0.0rc1" if spec["claasp_revision"] == (REPO / "CLAASP_REVISION").read_text().strip()
                       else None, "revision": spec["claasp_revision"]},
            "solver_output": {"solver_build": solver["build"], "solver_sha256": build_digest,
                              "solver_options": list(OPTIONS[engine][solver["configuration"]]) if measured else []},
            "verification": {"witness": {"valid": True, "objective": value,
                             "threshold_satisfied": status == "sat" and case.goal == "decide_weight_threshold"}
                             if checked else None,
                             "threshold": case.parameters.get("weight_limit"), "lower_bound": measured.get("bound"),
                             "solver_status": "infeasible" if status == "unsat" else status,
                             "independent_proof_verified": False},
            "provenance": {"source_case": case.execution.task.get("source_case", case.id),
                           "input_sha256": input_digest},
            "reproduction": reproducible, "availability": reason,
        }
        append_jsonl(args.output / "results.jsonl", [result])
        print(f"{case.id} {engine}/{solver['configuration']} seed={trial['seed']} {status}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("preview")
    preview.add_argument("paths", nargs="*", type=Path)
    execution = commands.add_parser("run")
    execution.add_argument("path", type=Path)
    execution.add_argument("--server", required=True, choices=SERVERS)
    execution.add_argument("--trial")
    execution.add_argument("--run-id")
    execution.add_argument("--cpu", type=int)
    for option in ("claasp-source", "bin-dir", "output"):
        execution.add_argument("--" + option, required=True, type=Path)
    generate = commands.add_parser("generate")
    generate.add_argument("case_path")
    generate.add_argument("output", type=Path)
    generate.add_argument("--solver", choices=ROUTES, required=True)
    generate.add_argument("--claasp-source", type=Path, required=True)
    generate.add_argument("--claasp-revision", required=True)
    args = parser.parse_args()
    if args.command == "preview":
        for path in args.paths or sorted((REPO / "benchmarks").rglob("campaign.json")):
            spec, trials = expand_campaign(REPO, path)
            print(json.dumps({"campaign": spec["id"], "trials": trials}, sort_keys=True))
    elif args.command == "generate":
        add_claasp(args.claasp_source, args.claasp_revision)
        data, case = read_case(REPO, args.case_path)
        print(generate_input(case, data, args.solver, args.output))
    else:
        run(args)


if __name__ == "__main__":
    main()
