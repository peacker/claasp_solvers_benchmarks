"""List and replay historical measurements without rewriting their recorded fields."""

from dataclasses import replace
import importlib
import json
import os
from pathlib import Path
import re
from shlex import join
import subprocess
import sys

from schemas.campaign import NAME, SHA1, SHA256, check_keys, describe_trial, read_object, stable_id
from schemas.schema import benchmark_from_dict, validate_result
from scripts.generate_model import generate_native_inputs, prepare_native_threshold

from scripts.metadata import BARE_METAL_RUNNER
from scripts.results import sha256_file, write_json

ARCHIVE_SERVERS = {"claasp-v32": "legacy-docker", "bare-metal": "private-epyc-bare-metal",
                   "craft08": "private-epyc-bare-metal"}
MODELS = {"kissat": "cnf", "rc2": "cnf", "z3": "smt2", "chuffed": "mzn", "cp-sat": "mzn"}


def relative_file(repo, value, directory, suffix):
    if not isinstance(value, str):
        raise ValueError("expected a repository-relative file path")
    path = (repo / value).resolve()
    if not path.is_relative_to(repo / directory) or path.suffix != suffix or not path.is_file():
        raise ValueError(f"invalid {directory} file: {value}")
    return path


def starting_case(row):
    solver = row["solver_output"]
    suffix = f"_{solver['solver_family']}_{row['execution']['solver']}"
    return row["benchmark_id"].removesuffix(suffix)


def load_archive(repo, path):
    path = relative_file(repo, str(path), "benchmarks", ".json")
    if path.name != "campaign.json":
        raise ValueError("expected a campaign.json file")
    spec = read_object(path)
    archive = spec.get("archive")
    if not isinstance(archive, dict) or archive.get("protocol") not in ARCHIVE_SERVERS:
        raise ValueError("archive requires a recognized replay protocol")
    legacy = archive["protocol"] == "claasp-v32"
    keys = {"schema_version", "id", "archive", "servers"}
    asset_keys = {"protocol", "results", "records", "cases"}
    check_keys(spec, keys if legacy else keys | {"claasp_revision"}, "archived campaign")
    check_keys({key: value for key, value in archive.items() if key != "solver_sha256"},
               asset_keys | {"harness_revision"} if legacy else asset_keys, "archive")
    hashes = archive.get("solver_sha256", {})
    if not isinstance(hashes, dict) or any(
        not isinstance(h, str) or not SHA256.fullmatch(h) for h in hashes.values()
    ):
        raise ValueError("archive solver pins must be executable SHA-256 digests")
    if spec["schema_version"] != 1 or not NAME.fullmatch(spec["id"]):
        raise ValueError("invalid archived campaign version or name")
    ref = archive["harness_revision"] if legacy else spec["claasp_revision"]
    if not isinstance(ref, str) or not SHA1.fullmatch(ref):
        raise ValueError("expected a full archived revision")
    server = ARCHIVE_SERVERS[archive["protocol"]]
    if spec["servers"] != [server]:
        raise ValueError("archived campaign server disagrees with its replay protocol")
    path = relative_file(repo, archive["results"], "results/legacy" if legacy else "results/verified", ".jsonl")
    cases = archive["cases"]
    if not isinstance(cases, dict) or not cases:
        raise ValueError("archive requires case definitions")
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if len(rows) != archive["records"]:
        raise ValueError(f"archive row count does not match {path.name}")
    grid = {}
    used = set()
    for row in rows:
        validate_result(row)
        e = row["execution"]
        if legacy:
            if e["runner"] != "docker" or row["claasp_output"]["version"] != "v3.2.0":
                raise ValueError("archived Docker result does not identify CLAASP v3.2.0")
            case_id = starting_case(row)
        else:
            if e["runner"] != BARE_METAL_RUNNER or row["claasp"]["revision"] != spec["claasp_revision"]:
                raise ValueError("archived native result disagrees with its manifest")
            case_id = row["benchmark_id"]
        if case_id not in cases:
            raise ValueError(f"missing archived case {case_id}")
        used.add(case_id)
        identifier = stable_id([spec["id"], row["benchmark_id"], e["solver"],
                                e.get("num_threads"), e.get("seed"), e.get("repeat"),
                                e.get("solver_configuration"), row.get("started_at") or row.get("created_at")])
        if identifier in grid:
            raise ValueError("archive has duplicate trial slots")
        grid[identifier] = (cases[case_id], row)
    if used != set(cases):
        raise ValueError("archive lists case definitions with no results")
    return spec, grid


def describe_trials(repo, spec, grid):
    """Project archived evidence onto the campaign trial description."""
    case_timeouts = {}
    trials = []
    for slot, (path, row) in grid.items():
        execution = row["execution"]
        seconds = execution.get("timeout_seconds")
        if seconds is None and spec["archive"]["protocol"] != "claasp-v32":
            if path not in case_timeouts:
                _, case = case_definition(repo, spec, path, row)
                case_timeouts[path] = case.execution.timeout_seconds
            seconds = case_timeouts[path]
        digest = solver_digest(spec, row)
        solver = {"engine": execution["solver"], "configuration": execution.get("solver_configuration") or "default",
                  "build": digest or row.get("solver_output", {}).get("solver_version")}
        settings = {"case_id": row["benchmark_id"], "case_sha256": None, "solver": solver,
                    "claasp_revision": spec.get("claasp_revision"), "server": spec["servers"][0],
                    "cores": execution.get("num_threads"), "timeout_seconds": seconds}
        trials.append(describe_trial(settings, path, row, execution.get("repeat"), execution.get("seed"),
                                     settings_id=row.get("settings_id"), slot_id=slot))
    return trials


def case_definition(repo, spec, path, row):
    archive = spec["archive"]
    if archive["protocol"] == "claasp-v32":
        if not path.startswith(("benchmarks/smoke/", "benchmarks/extended/")) or not path.endswith(".json") or ".." in Path(path).parts:
            raise ValueError(f"invalid archived Docker case path {path}")
        ref = archive["harness_revision"]
        data = json.loads(subprocess.check_output(["git", "-C", str(repo), "show", f"{ref}:{path}"], text=True))
        if data["id"] != starting_case(row):
            raise ValueError("legacy manifest ID differs from the archive")
        if any(value != row["execution"].get(key) for key, value in data["execution"].items() if key != "solver"):
            raise ValueError("legacy benchmark execution settings differ from the archive")
    else:
        target = relative_file(repo, path, "benchmarks", ".json")
        data = json.loads(target.read_text())
        if isinstance(data, list):
            matching = [item for item in data if item["id"] == row["benchmark_id"]]
            if len(matching) != 1:
                raise ValueError("archived native case must identify one manifest entry")
            data = matching[0]
        if data["id"] != row["benchmark_id"] or data["execution"]["source_case"] != row["provenance"]["source_case"]:
            raise ValueError("native manifest ID or source differs from the archive")
    for field in ("primitive", "primitive_family", "parameters", "goal", "analysis", "tier"):
        if data[field] != row[field]:
            raise ValueError(f"{data['id']}: {field} differs from the archive")
    return data, benchmark_from_dict(data, path)


def archived_input_digest(row):
    source = row.get("provenance") or {}
    return source.get("input_sha256") or source.get("staged_input_sha256")


def prepare_native(row, case, root, scratch):
    from scripts.replay.bare_metal import COMMANDS
    from scripts.execution.upstream_solver_io import write_wcnf

    source = root / "claasp" / case.execution.task["source_case"]
    if not source.is_dir():
        generate_native_inputs(case, source)
    provenance = row["provenance"]
    if provenance.get("source_lp_sha256") and sha256_file(source / "model.lp") != provenance["source_lp_sha256"]:
        raise ValueError(f"{case.id}: regenerated base LP differs from the recorded digest")
    engine = row["execution"]["solver"]
    inputs = source
    if case.goal == "decide_weight_threshold" and (source / "objective.json").is_file():
        inputs = scratch / "threshold"
        prepare_native_threshold(source, inputs, case.execution.task["weight_limit"])
    if engine in COMMANDS:
        weights = json.loads((source / "objective.json").read_text())["dimacs_ids"]
        selected = scratch / "model.wcnf"
        write_wcnf(inputs / "model.cnf", weights, selected)
    else:
        selected = inputs / f"model.{MODELS.get(engine, 'lp')}"
    expected = archived_input_digest(row)
    if not expected or sha256_file(selected) != expected:
        raise ValueError(f"{case.id}/{engine}: regenerated solver input differs from the archive")
    return source, selected


def solver_digest(spec, row):
    return (row.get("solver_output", {}).get("solver_sha256")
            or spec["archive"].get("solver_sha256", {}).get(row["execution"]["solver"]))


def recipe(spec, manifest, path, row, slot, ref, repo_url):
    from scripts.run_campaign import CLI

    archive = spec["archive"]
    legacy = archive["protocol"] == "claasp-v32"
    engine = row["execution"]["solver"]
    case_ref = archive["harness_revision"] if legacy else ref
    args = [*CLI, "run", str(manifest), "--server", spec["servers"][0], "--trial", slot]
    commands = [join(["git", "checkout", "--detach", ref])]
    if legacy:
        commands.append(join([*args, "--output", "replay"]) + ' --legacy-image "${CLAASP_V32_IMAGE:?Set CLAASP_V32_IMAGE to an immutable v3.2.0 image reference}"')
        limitations = ["The archive records the CLAASP version and solver settings. It does not identify the original CLAASP source commit or Docker image digest."]
        generator = f"{repo_url}/blob/{ref}/scripts/replay/worker.py"
    else:
        commands.extend([
            join(["git", "clone", "https://github.com/Crypto-TII/claasp", "claasp-source"]),
            join(["git", "-C", "claasp-source", "checkout", "--detach", spec["claasp_revision"]]),
            join([*args, "--output", "input-check", "--claasp-source", "claasp-source", "--prepare-only"]),
        ])
        replay = join([*args, "--output", "replay", "--claasp-source", "claasp-source"])
        replay += ' --suite-root "${NATIVE_SUITE_ROOT:?Set NATIVE_SUITE_ROOT to the archived native suite}"'
        if row.get("campaign") == "trail_comparison_01":
            replay += ' --tool-root "${NATIVE_TOOL_ROOT:?Set NATIVE_TOOL_ROOT to the trail-comparison tools}"'
        commands.append(replay)
        limitations = ["The native replay uses the supplied historical solver suite and tool variants."]
        if not solver_digest(spec, row):
            limitations.append("The archive does not identify the exact solver executable checksum.")
        generator = f"{repo_url}/blob/{ref}/scripts/generate_model.py"
    solver = row.get("solver_output", {})
    replay = {
        "campaign_url": f"{repo_url}/blob/{ref}/{manifest}",
        "case_url": f"{repo_url}/blob/{case_ref}/{path}",
        "generator_url": generator,
        "input_sha256": archived_input_digest(row),
        "commands": commands,
        "recorded_solver": engine, "recorded_solver_options": solver.get("solver_options"),
        "solver_build": solver.get("solver_version") or row.get("solver", {}).get("version"),
        "limitations": limitations, "historical": True,
    }
    if legacy:
        replay["claasp_method"] = row["execution"].get("claasp_method") or row["claasp_output"].get("method_name")
    else:
        replay["claasp_revision"] = spec["claasp_revision"]
    if digest := solver_digest(spec, row):
        replay["solver_sha256"] = digest
    return replay


def prepare_legacy_replay(repo, args, description, row, case):
    from scripts.execution.runner import DockerRunner

    image = args.legacy_image
    if not image or not re.search(r"(?:@sha256:|^sha256:)[0-9a-f]{64}$", image):
        raise ValueError("supply an immutable --legacy-image for the recorded CLAASP v3.2.0 runtime")
    solver = row["solver_output"]
    keys = {"version": "solver_version", "options": "solver_options", "executable": "solver_executable",
            "solver_selector": "solver_selector", "command_format": "solver_command_format"}
    selection = {
        "claasp_version": row["claasp_output"]["version"],
        "family": solver["solver_family"], "solver": description["solver"]["engine"],
        "metadata": {target: solver[key] for target, key in keys.items() if solver.get(key) is not None},
    }
    runner = DockerRunner(repo, image=image, mount_source=False, archive_selection=selection)

    def execute():
        # The worker validates the recorded CLAASP version and solver registry
        # inside the supplied image before starting any timed solver call.
        result = runner.run(case, args.output)
        if not isinstance(result, list) or len(result) != 1 or result[0]["benchmark_id"] != row["benchmark_id"]:
            raise ValueError(f"archived Docker replay did not execute the selected solver: {result}")
        return result[0]

    return execute


def prepare_native_replay(args, description, row, case, root, source, protocol):
    from scripts.replay.bare_metal import COMMANDS, read_lp, trial

    suite = args.suite_root.resolve(strict=True) if args.suite_root else None
    if not suite:
        raise ValueError("native archive replay requires --suite-root with the historical solver tools")
    tools = args.tool_root.resolve(strict=True) if args.tool_root else suite
    if row.get("campaign") == "trail_comparison_01" and args.tool_root is None:
        raise ValueError("the trail comparison uses a separate --tool-root for its portfolio and SCIP tools")
    if not all((suite / name).is_file() for name in ("run-plan.json", "run_remaining.py", "native_smoke.py", "craft08_campaign.py")):
        raise ValueError("the native suite is missing the historical driver files")
    if not (tools / "portfolio.py").is_file() or not (tools / "scip_runner.py").is_file():
        raise ValueError("the selected native tool directory lacks the portfolio or SCIP launcher")
    stage_plan = read_object(suite / "run-plan.json")
    if not row["claasp"]["revision"].startswith(stage_plan["sources"]["claasp_v5_commit"]):
        raise ValueError("the native suite CLAASP revision differs from the archive")
    (root / "run-plan.json").symlink_to(suite / "run-plan.json")
    if (suite / "solvers").exists():
        (root / "solvers").symlink_to(suite / "solvers")
    python_paths = [str(suite), str(suite / "solvers/python"), str(suite / "solvers/pilot-python")]
    sys.path[:0] = python_paths
    os.environ["PYTHONPATH"] = os.pathsep.join([*python_paths, str(Path(__file__).resolve().parents[2]),
                                               os.environ.get("PYTHONPATH", "")])
    os.environ.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", LC_ALL="C")
    native_smoke = importlib.import_module("native_smoke")
    native_smoke.ROOT = root
    # Load the original solver kernels after setting their staging root. This is only
    # reached with a suite path supplied by the caller, never from an archive record.
    native_driver = importlib.import_module("run_remaining")
    native_driver.base.ROOT = tools
    native_driver.base.SOURCE = source
    engine = description["solver"]["engine"]
    cores = description["cores"]
    seconds = description["timeout_seconds"]
    repeat = description["attempt"]
    affinity = row["execution"].get("affinity") or list(range(cores))
    if affinity != list(range(affinity[0], affinity[0] + cores)) or not set(affinity) <= os.sched_getaffinity(0):
        raise ValueError("recorded native CPU affinity is unavailable")
    binary = None
    if engine == "innovium":
        binary = Path(native_smoke.INNOVIUM)
    elif engine == "gurobi":
        binary = native_smoke.GUROBI_HOME / "bin/gurobi_cl"
    elif engine in COMMANDS:
        binary_root = tools if engine == "open-wbo" and row.get("campaign") == "trail_comparison_01" else suite
        binary = binary_root / "solvers/maxsat/bin" / COMMANDS[engine][0]
    build = description["solver"]["build"]
    if build and SHA256.fullmatch(build) and (binary is None or sha256_file(binary) != build):
        raise ValueError(f"{engine}: supplied binary does not match the recorded executable digest")
    if protocol == "craft08":
        model = read_lp(source / "model.lp")
        return lambda: native_driver.base.trial(engine, args.output, cores, repeat - 1, seconds, model)
    stride = 32 if engine in {"z3", "chuffed", "kissat", "open-wbo"} else 1
    execution = replace(case.execution, num_threads=cores, timeout_seconds=seconds,
                        seed=description["seed"] - stride * (repeat - 1))
    case = replace(case, execution=execution)
    return lambda: trial(case, engine, root, args.output / "runs", description["claasp_revision"], repeat,
                         cpu=affinity[0])


def save_craft_replay(output, row):
    write_json(output / "replay.json", row)


def archived_executor(repo, args, spec, selected_trial, grid, add_claasp):
    """Prepare one archive replay using the checks its solver environment supports."""
    protocol = spec["archive"]["protocol"]
    _, row = grid[selected_trial["slot_id"]]
    _, case = case_definition(repo, spec, selected_trial["case_path"], row)
    if protocol == "claasp-v32":
        if args.prepare_only:
            raise ValueError("this archived CLAASP API constructs its input inside the Docker worker")
        replay = prepare_legacy_replay(repo, args, selected_trial, row, case)
    else:
        if args.claasp_source is None:
            raise ValueError("native archive replay requires --claasp-source at the recorded v5 revision")
        add_claasp(args.claasp_source, spec["claasp_revision"])
        root = args.output / "staged"
        scratch = args.output / "input-check"
        scratch.mkdir()
        source, selected = prepare_native(row, case, root, scratch)
        print(f"{sha256_file(selected)}  {selected}")
        if args.prepare_only:
            return lambda _trial, _directory: None, None
        replay = prepare_native_replay(args, selected_trial, row, case, root, source, protocol)

    def execute(trial, _directory):
        return {**replay(), "replay_of": trial["slot_id"]}

    return execute, save_craft_replay if protocol == "craft08" else None
