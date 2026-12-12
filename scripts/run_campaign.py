"""Expand, run, and reproduce trials from a committed campaign manifest."""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import random
from shlex import join
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from schemas.campaign import SERVERS, expand_campaign, read_case, stable_id
from scripts.claasp_bench import archive_replay, balanced_paper
from scripts.claasp_bench.linear_calibration import build_relation, speck_suite_models
from scripts.claasp_bench.maxsat import write_wcnf
from scripts.claasp_bench.metadata import machine_metadata
from scripts.claasp_bench.native_inputs import at_most
from scripts.claasp_bench.option_screen import OPTIONS, cases_suffix, control, now, run_trial, sha256_file, solver_command, write_json
from scripts.claasp_bench.results import append_jsonl
from scripts.claasp_bench.socket_option_portfolio import portfolio, qualify, topology, worker_commands

REPO = Path(__file__).resolve().parents[1]
CLAASP_URL = "https://github.com/Crypto-TII/claasp"
REPO_URL = "https://github.com/peacker/claasp_solvers_benchmarks"
CLI = ["python3", "-u", "scripts/run_campaign.py"]
ROUTES = {
    "kissat": ("decide_weight_threshold", "SAT"),
    "open-wbo": ("minimize_trail_weight", "MAXSAT"),
}


def revision(root):
    return subprocess.check_output(["git", "-c", f"safe.directory={root}", "-C", str(root),
                                    "rev-parse", "HEAD"], text=True).strip()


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


def recipe(path, ref, trial, digest, binary_digest, cpu, timer_digest=None, worker_cpus=None):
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
    affinity_args = ["--cpu", str(cpu)] if worker_cpus is None else []
    verify = join([*CLI, "run", path, "--server", trial["server"], "--trial", trial["slot_id"],
                   "--claasp-source", "claasp-source", "--bin-dir", "bin", *affinity_args, "--output", "replay"])
    model_name = "model." + cases_suffix(engine)
    hashes = [(binary_digest, f"bin/{engine}"), (digest, model_name)]
    if timer_digest:
        hashes.append((timer_digest, "bin/gnu-time"))
    checks = [join(["printf", "%s\\n", f"{checksum}  {filename}"]) + " | sha256sum -c -"
              for checksum, filename in hashes]
    config = trial["solver"]["configuration"]
    binary_path = Path("bin") / engine
    model_path = Path(model_name)
    replay = {
        "campaign_url": f"{REPO_URL}/blob/{ref}/{path}", "case_url": f"{REPO_URL}/blob/{ref}/{case_path}",
        "generator_url": f"{REPO_URL}/blob/{ref}/scripts/run_campaign.py",
        "claasp_revision": version, "input_sha256": digest, "solver_sha256": binary_digest,
        "commands": [*checkout, generate, *checks, verify],
    }
    if worker_cpus is None:
        replay["solver_argv"] = solver_command(engine, binary_path, OPTIONS[engine][config], trial["seed"], model_path)
    else:
        commands = worker_commands(engine, binary_path, config, trial["seed"], len(worker_cpus), model_path)
        replay["worker_argv"] = [{"cpu": cpu, "seed": seed, "argv": command}
                                 for (cpu, seed), command in zip(
                                     enumerate_worker_seeds(worker_cpus, trial["seed"]), commands, strict=True)]
    return replay


def common_weight_recipe(path, ref, trial, input_digest, solver_digest, cpu, timer_digest):
    source = Path("model")
    engine = trial["solver"]["engine"]
    version = trial["claasp_revision"]
    if engine == "kissat":
        argv = ["bin/kissat", "--seed=1", str(source / "model.cnf")]
    else:
        argv, _ = balanced_paper.model_command(Path("bin"), source, engine, trial["timeout_seconds"])
        if engine == "scip":
            argv[0] = "python3"
    commands = [
        join(["git", "checkout", "--detach", ref]),
        join(["git", "clone", CLAASP_URL, "claasp-source"]),
        join(["git", "-C", "claasp-source", "checkout", "--detach", version]),
        join([*CLI, "generate-common", trial["case_path"], str(source), "--claasp-source", "claasp-source",
              "--claasp-revision", version]),
        join([*CLI, "run", path, "--server", trial["server"], "--trial", trial["slot_id"],
              "--claasp-source", "claasp-source", "--bin-dir", "bin", "--cpu", str(cpu), "--output", "replay"]),
    ]
    replay = {
        "campaign_url": f"{REPO_URL}/blob/{ref}/{path}",
        "case_url": f"{REPO_URL}/blob/{ref}/{trial['case_path']}",
        "generator_url": f"{REPO_URL}/blob/{ref}/scripts/claasp_bench/balanced_paper.py",
        "claasp_revision": version, "input_sha256": input_digest,
        "commands": commands, "solver_argv": argv,
        "timer_sha256": timer_digest,
    }
    if solver_digest:
        replay["solver_sha256"] = solver_digest
    else:
        replay["solver_build"] = trial["solver"]["build"]
    return replay


@dataclass(frozen=True)
class TrialEnvironment:
    manifest_path: str
    revision: str
    cpu: int | None
    timer: Path | None
    timer_digest: str | None
    worker_cpus: list[int] | None
    companion: int | None


def prepare_common_weight_trials(args, spec, selected, environment):
    protocol = spec["schedule"]["common_weight"]
    binaries = args.bin_dir.resolve()
    add_claasp(args.claasp_source, spec["claasp_revision"])
    solvers = {trial["solver"]["engine"]: trial["solver"] for trial in selected}
    builds = {engine: balanced_paper.verify_build(binaries, solver) for engine, solver in solvers.items()}
    sources = {}
    for path in dict.fromkeys([*(t["case_path"] for t in selected), protocol["control_case"]]):
        data, case = read_case(REPO, path)
        source = args.output / "inputs" / case.id
        balanced_paper.generate_case(data, case, source)
        sources[path] = data, source

    def run_trial(path, engine, directory, seconds):
        data, source = sources[path]
        fields = {**data, "source_case": data["execution"]["source_case"], "hashes": data["input_sha256"],
                  "calibration": data.get("calibration")}
        return balanced_paper.run_trial(binaries, source, {"campaign": spec["id"],
                                      "claasp_revision": spec["claasp_revision"]}, fields, engine, directory, seconds)

    controls = [run_trial(protocol["control_case"], engine, args.output / "control" / engine,
                          protocol["control_timeout_seconds"]) for engine in builds]
    write_json(args.output / "control-results.json", controls)
    if any(row["status"] != "optimum" for row in controls):
        raise ValueError("a solver failed the common optimum control")

    def execute(trial, directory):
        engine = trial["solver"]["engine"]
        row = run_trial(trial["case_path"], engine, directory, trial["timeout_seconds"])
        row["reproduction"] = common_weight_recipe(
            environment.manifest_path, environment.revision, trial, row["provenance"]["input_sha256"],
            builds[engine], environment.cpu, environment.timer_digest)
        row["provenance"]["measurement_binary_sha256"] = environment.timer_digest
        row["solver_output"] = {"solver_build": trial["solver"]["build"], "solver_sha256": builds[engine]}
        return row

    return execute


def enumerate_worker_seeds(cpus, base_seed):
    return zip(cpus, range(base_seed, base_seed + len(cpus)), strict=True)


def trial_blocks(selected, schedule):
    """Order matched variants together. Budgeted campaigns cover a seed before advancing."""
    if not schedule:
        return [[trial] for trial in selected]
    by_case_and_seed = {}
    for trial in selected:
        by_case_and_seed.setdefault((trial["case_path"], trial["seed"]), []).append(trial)
    rng = random.Random(schedule["shuffle_seed"])
    shuffle_cases = schedule.get("shuffle_cases", "common_weight" not in schedule)
    if "budget_seconds" in schedule:
        by_seed = {}
        for (_, seed), group in by_case_and_seed.items():
            by_seed.setdefault(seed, []).append(group)
        blocks = []
        for groups in by_seed.values():
            if shuffle_cases:
                rng.shuffle(groups)
            blocks.extend(groups)
    else:
        blocks = list(by_case_and_seed.values())
        if shuffle_cases:
            rng.shuffle(blocks)
    for block in blocks:
        rng.shuffle(block)
    return blocks


def approved_blocks(blocks, budget_seconds, started, progress):
    for block in blocks:
        allowance = sum(t["timeout_seconds"] + 4 for t in block) + 10
        if budget_seconds is not None and time.monotonic() - started + allowance > budget_seconds:
            progress["termination"] = "campaign_budget"
            break
        yield from block


def plan_campaign(path):
    if "archive" in json.loads((REPO / path).read_text()):
        spec, grid = archive_replay.load_archive(REPO, path)
        return spec, archive_replay.describe_trials(REPO, spec, grid), grid
    spec, trials = expand_campaign(REPO, path)
    return spec, trials, None


def trial_progress(selected):
    return {"finished": False, "completed_trials": 0, "planned_trials": len(selected), "termination": "all_trials"}


def save_trial_result(output, row):
    append_jsonl(output / "results.jsonl", [row])


@dataclass(frozen=True)
class CampaignSelection:
    spec: dict
    trials: list[dict]
    archive: dict | None
    manifest_path: str
    revision: str

    def matched(self, args):
        return self.spec.get("schedule") is not None and args.trial is None


@dataclass(frozen=True)
class PreparedExecution:
    execute: Callable
    started: float
    progress: dict
    save_result: Callable = save_trial_result


def read_and_validate_campaign(args):
    spec, trials, archive = plan_campaign(args.path)
    ref = revision(REPO)
    manifest_path = (REPO / args.path).resolve().relative_to(REPO).as_posix()
    selected = [t for t in trials if t["server"] == args.server and args.trial in {None, t["slot_id"]}]
    if archive is not None:
        if args.trial is None or not selected:
            raise ValueError("select an archived trial slot and its recorded server profile")
    else:
        if (args.claasp_source is None or args.bin_dir is None or getattr(args, "prepare_only", False)
                or getattr(args, "legacy_image", None)):
            raise ValueError("declarative runs require --claasp-source and --bin-dir")
        if not selected:
            raise ValueError("no trials selected for this server")
        schedule = spec.get("schedule") or {}
        case_paths = [*spec["cases"]]
        for settings in (schedule.get("portfolio"), schedule.get("common_weight")):
            if settings:
                case_paths.append(settings["control_case"])
        tracked = ["scripts", "schemas", manifest_path, *case_paths]
        check = subprocess.run(["git", "-C", str(REPO), "diff", "--quiet", "HEAD", "--", *tracked], check=False)
        if check.returncode:
            raise ValueError("commit changes to the campaign, cases, and runner before recording a trial")
        subprocess.run(["git", "-C", str(REPO), "ls-files", "--error-unmatch", manifest_path, *case_paths],
                       check=True, stdout=subprocess.DEVNULL)
    return CampaignSelection(spec, selected, archive, manifest_path, ref)


def run(args):
    # 1. Read the manifest, validate it, and select the requested trials.
    selection = read_and_validate_campaign(args)

    # 2. Prepare inputs and run the preflight checks for this solver and execution setup.
    prepared = prepare_execution(args, selection)

    # 3. Execute and verify each benchmark trial.
    results = execute_trials(args, selection, prepared)

    # 4. Save the results as they arrive, so completed trials survive interruptions.
    save_results(args, selection, prepared, results)


def prepare_execution(args, selection):
    spec = selection.spec
    selected = selection.trials
    manifest_path, ref = selection.manifest_path, selection.revision
    if selection.archive is not None:
        args.output = args.output.resolve()
        args.output.mkdir(parents=True)
        execute, recorder = archive_replay.archived_executor(
            REPO, args, spec, selected[0], selection.archive, add_claasp)
        return PreparedExecution(execute, time.monotonic(), trial_progress(selected),
                                 recorder if recorder is not None else save_trial_result)
    schedule = spec.get("schedule")
    portfolio_spec = selected[0].get("portfolio")
    common_weight = selected[0].get("common_weight")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=not schedule)
    binaries = args.bin_dir.resolve()
    os.environ.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", LC_ALL="C")
    cpu = timer = timer_digest = worker_cpus = companion = None
    if portfolio_spec:
        if args.cpu is not None:
            raise ValueError("portfolio worker CPUs are determined by socket topology")
        worker_cpus, companion = topology(portfolio_spec["background_cpu"], spec["cores"][0])
    else:
        allowed = sorted(os.sched_getaffinity(0))
        cpu = args.cpu if args.cpu is not None else allowed[0]
        if cpu not in allowed:
            raise ValueError("requested CPU is outside the available affinity")
        os.sched_setaffinity(0, {cpu})
        timer_pin = (schedule or {}).get("timer_sha256")
        timer = binaries / "gnu-time" if timer_pin else Path("/usr/bin/time")
        if not timer.is_file() or not os.access(timer, os.X_OK):
            raise ValueError(f"GNU time is required at {timer}")
        if timer_pin:
            timer_digest = sha256_file(timer)
            if timer_digest != timer_pin:
                raise ValueError("GNU time executable hash differs from manifest")
    if schedule:
        os.setpriority(os.PRIO_PROCESS, 0, 19)
    progress = trial_progress(selected)
    environment = TrialEnvironment(manifest_path, ref, cpu, timer, timer_digest, worker_cpus, companion)
    if common_weight:
        execute = prepare_common_weight_trials(args, spec, selected, environment)
        started = time.monotonic()
    else:
        execute, started = prepare_option_trials(args, spec, selected, environment, progress)

    return PreparedExecution(execute, started, progress)


def execute_trials(args, selection, prepared):
    """Yield checked results in scheduled order, under the shared campaign budget."""
    schedule = selection.spec.get("schedule")
    budget = schedule.get("budget_seconds") if selection.matched(args) else None
    blocks = trial_blocks(selection.trials, schedule)
    for trial in approved_blocks(blocks, budget, prepared.started, prepared.progress):
        row = prepared.execute(trial, args.output / "runs" / trial["slot_id"])
        if row is not None:
            yield trial, row


def save_results(args, selection, prepared, results):
    run_id = args.run_id or uuid.uuid4().hex
    ref, manifest_path = selection.revision, selection.manifest_path
    for trial, row in results:
        row.update(
            trial_id=stable_id([ref, manifest_path, run_id, trial["slot_id"]]),
            settings_id=trial["settings_id"], campaign_revision=ref, campaign_path=manifest_path,
            campaign_run_id=run_id, trial_slot=trial["slot_id"],
        )
        prepared.save_result(args.output, row)
        prepared.progress["completed_trials"] += 1
        solver = trial["solver"]
        print(f"{trial['case_id']} {solver['engine']}/{solver['configuration']} seed={trial['seed']} {row['status']}",
              flush=True)
    if selection.matched(args):
        prepared.progress.update(finished=True)
        write_json(args.output / "checkpoint.json", prepared.progress)


def prepare_option_trials(args, spec, selected, environment, progress):
    portfolio_spec = selected[0].get("portfolio")
    binaries = args.bin_dir.resolve()
    runner, label = SERVERS[args.server]
    machine = {**machine_metadata(), "node": label}
    worker_cpus = environment.worker_cpus

    inputs, digests = {}, {}
    loaded = False

    def prepare(case, data, engine, binary, build):
        nonlocal loaded
        if not loaded:
            add_claasp(args.claasp_source, spec["claasp_revision"])
            loaded = True
        key = engine, build
        if key not in digests:
            digests[key] = verify_build(engine, binary, build)
        input_key = case.id, engine
        if input_key not in inputs:
            start = time.monotonic()
            source = args.output / "inputs" / stable_id(input_key) / ("model." + cases_suffix(engine))
            source.parent.mkdir(parents=True)
            input_digest = generate_input(case, data, engine, source)
            inputs[input_key] = source, input_digest, time.monotonic() - start
        return digests[key], inputs[input_key]

    cases, reasons, prepared = {}, {}, {}
    configurations = {}
    # Prepare every runnable input before starting any timed trial.
    for trial in selected:
        path = trial["case_path"]
        if path not in cases:
            cases[path] = read_case(REPO, path)
        data, case = cases[path]
        solver = trial["solver"]
        engine, config = solver["engine"], solver["configuration"]
        binary = binaries / engine
        slot = trial["slot_id"]
        reason = unavailable(trial, case, binary)
        reasons[slot] = reason
        if reason:
            if portfolio_spec:
                raise ValueError(f"{case.id}: {reason}")
            continue
        prepared[slot] = prepare(case, data, engine, binary, solver["build"])
        configurations.setdefault(engine, {})[config] = OPTIONS[engine][config]

    # Select the control from the execution setup. A socket-qualified portfolio
    # checks its timing and answer together. A single process checks known answers.
    if portfolio_spec:
        solver = selected[0]["solver"]
        engine = solver["engine"]
        binary = binaries / engine
        data, control_case = read_case(REPO, portfolio_spec["control_case"])
        if reason := unavailable(selected[0], control_case, binary):
            raise ValueError(f"{control_case.id}: {reason}")
        _, (control_source, _, _) = prepare(control_case, data, engine, binary, solver["build"])
        started = time.monotonic()
        qualification = qualify(args.output, engine, binary, control_source, portfolio_spec,
                                worker_cpus, environment.companion)
        if not qualification["passed"]:
            progress.update(finished=True, termination="qualification_failed")
            write_json(args.output / "checkpoint.json", progress)
            raise ValueError("socket qualification failed; see qualification.json")
    else:
        started = time.monotonic()
        for engine, options in configurations.items():
            root = args.output if len(configurations) == 1 else args.output / "controls" / engine
            root.mkdir(parents=True, exist_ok=True)
            control(root, engine, binaries / engine, environment.timer, options)

    def execute(trial, directory):
        data, case = cases[trial["case_path"]]
        solver = trial["solver"]
        engine = solver["engine"]
        binary = binaries / engine
        slot = trial["slot_id"]
        reason = reasons[slot]
        measured = {}
        generation_seconds = None
        reproducible = None
        input_digest = None
        build_digest = None
        if reason:
            status = "skipped"
        else:
            build_digest, (source, input_digest, generation_seconds) = prepared[slot]
            if worker_cpus is not None:
                measured, _ = portfolio(engine, binary, source, solver["configuration"], trial["seed"],
                                        worker_cpus, trial["timeout_seconds"], directory)
            else:
                command = solver_command(engine, binary, OPTIONS[engine][solver["configuration"]], trial["seed"], source)
                measured = run_trial(engine, command, source, directory, trial["timeout_seconds"], environment.timer)
            status = {"optimal": "optimum", "infeasible": "unsat", "feasible": "sat"}.get(
                measured["status"], measured["status"])
            if case.execution.expected_status and status not in {case.execution.expected_status, "timeout"}:
                raise ValueError(f"{case.id}: result disagrees with reference status")
            if status == "optimum" and "reference_optimum" in data and measured["objective"] != data["reference_optimum"]:
                raise ValueError(f"{case.id}: result disagrees with reference optimum")
            reproducible = recipe(environment.manifest_path, environment.revision, trial, input_digest, build_digest,
                                  environment.cpu, environment.timer_digest, worker_cpus)
        value = measured.get("objective")
        checked = measured.get("witness_verified", False)
        result = {
            "schema_version": 1, "campaign": spec["id"], "benchmark_id": case.id,
            "primitive": case.primitive, "primitive_family": case.primitive_family,
            "goal": case.goal, "analysis": case.analysis, "tier": case.tier, "parameters": case.parameters,
            "status": status, "started_at": measured.get("started_at") or now(),
            "model_family": ROUTES.get(engine, (None, None))[1],
            "execution": {"runner": runner, "host": label, "machine": machine, "server_profile": args.server,
                          "solver": engine, "solver_configuration": solver["configuration"], "num_threads": trial["cores"],
                          "observed_threads": 1 if measured else None, "affinity": [environment.cpu] if measured else [],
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
        if environment.timer_digest:
            result["provenance"]["measurement_binary_sha256"] = environment.timer_digest
        if worker_cpus is not None and measured:
            result["execution"].update(protocol="socket-qualified-portfolio", observed_threads=len(worker_cpus),
                                       affinity=worker_cpus)
            result["solver_output"].update(
                worker_seeds=[seed for _, seed in enumerate_worker_seeds(worker_cpus, trial["seed"])],
                winner=measured["winner"],
            )
            result["resources"].update(portfolio_sampled_peak_rss_kib=measured["sampled_peak_rss_kib"],
                                       peak_memory_method="sampled_worker_rss_sum")
            result["provenance"]["socket_qualification"] = "qualification.json"
        return result

    return execute, started


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("preview")
    preview.add_argument("paths", nargs="*", type=Path)
    execution = commands.add_parser("run")
    execution.add_argument("path", type=Path)
    execution.add_argument("--server", required=True, choices=[*SERVERS, *sorted(set(archive_replay.ARCHIVE_SERVERS.values()))])
    execution.add_argument("--trial")
    execution.add_argument("--run-id")
    execution.add_argument("--cpu", type=int)
    execution.add_argument("--output", required=True, type=Path)
    for option in ("claasp-source", "bin-dir", "suite-root", "tool-root"):
        execution.add_argument("--" + option, type=Path)
    execution.add_argument("--legacy-image", help="immutable image explicitly supplied for a v3.2.0 archive replay")
    execution.add_argument("--prepare-only", action="store_true")
    generate = commands.add_parser("generate")
    generate.add_argument("case_path")
    generate.add_argument("output", type=Path)
    generate.add_argument("--solver", choices=ROUTES, required=True)
    generate.add_argument("--claasp-source", type=Path, required=True)
    generate.add_argument("--claasp-revision", required=True)
    common = commands.add_parser("generate-common")
    common.add_argument("case_path")
    common.add_argument("output", type=Path)
    common.add_argument("--claasp-source", type=Path, required=True)
    common.add_argument("--claasp-revision", required=True)
    args = parser.parse_args()
    if args.command == "preview":
        for path in args.paths or sorted((REPO / "benchmarks").rglob("campaign.json")):
            spec, trials, _ = plan_campaign(path)
            if "schedule" in spec:
                trials = [trial for server in spec["servers"]
                          for block in trial_blocks([t for t in trials if t["server"] == server], spec["schedule"])
                          for trial in block]
            print(json.dumps({"campaign": spec["id"], "trials": trials}, sort_keys=True))
    elif args.command == "generate":
        add_claasp(args.claasp_source, args.claasp_revision)
        data, case = read_case(REPO, args.case_path)
        print(generate_input(case, data, args.solver, args.output))
    elif args.command == "generate-common":
        add_claasp(args.claasp_source, args.claasp_revision)
        data, case = read_case(REPO, args.case_path)
        print(json.dumps(balanced_paper.generate_case(data, case, args.output), sort_keys=True))
    else:
        run(args)


if __name__ == "__main__":
    main()
