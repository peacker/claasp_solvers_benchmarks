"""Schema and deterministic expansion for declarative campaign manifests."""

from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re

from .schema import benchmark_from_dict

CAMPAIGN_FILENAME = "campaign.json"
SHA1 = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
SERVERS = {
    "github-hosted-linux": ("github_hosted", "GitHub-hosted Linux"),
    "private-epyc": ("container", "AMD EPYC 7763 container"),
}


def read_object(path):
    value = json.loads(path.read_text())
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected one JSON object")
    return value


def check_keys(value, expected, context):
    if not isinstance(value, dict) or set(value) != expected:
        raise ValueError(f"{context}: expected fields {', '.join(sorted(expected))}")


def read_case(repo, path):
    manifest = (repo / path).resolve()
    if not manifest.is_relative_to(repo / "benchmarks") or manifest.suffix != ".json" or manifest.name == CAMPAIGN_FILENAME:
        raise ValueError(f"invalid case manifest path {path!r}")
    data = read_object(manifest)
    case = benchmark_from_dict(data, str(manifest))
    return data, case


def positive_values(values, field):
    if not isinstance(values, list) or not values or any(type(i) is not int or i < 1 for i in values):
        raise ValueError(f"{field}: expected a nonempty list of positive integers")
    if len(set(values)) != len(values):
        raise ValueError(f"{field}: duplicate values")
    return values


def stable_id(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def describe_trial(settings, case_path, case, attempt, seed, *, settings_id=None, slot_id=None):
    """Use the same trial fields for new runs and reconstructed archive slots."""
    if settings_id is None:
        settings_id = stable_id(settings)
    return {**settings, "case_path": case_path, "settings_id": settings_id,
            "goal": case["goal"], "analysis": case["analysis"], "primitive": case["primitive"],
            "attempt": attempt, "seed": seed,
            "slot_id": slot_id if slot_id is not None else stable_id([settings_id, attempt, seed])}


def expand_campaign(repo: Path, path: Path):
    repo = repo.resolve()
    path = (repo / path).resolve()
    if not path.is_relative_to(repo / "benchmarks") or path.name != CAMPAIGN_FILENAME:
        raise ValueError("expected a benchmarks/**/campaign.json file")
    spec = read_object(path)
    check_keys({key: value for key, value in spec.items() if key != "schedule"},
               {"schema_version", "id", "claasp_revision", "cases", "solvers", "servers",
                "cores", "timeout_seconds", "seeds"}, "campaign")
    if type(spec["schema_version"]) is not int or spec["schema_version"] != 1:
        raise ValueError("unsupported campaign schema version")
    if not isinstance(spec["id"], str) or not NAME.fullmatch(spec["id"]):
        raise ValueError("invalid campaign id")
    if not isinstance(spec["claasp_revision"], str) or not SHA1.fullmatch(spec["claasp_revision"]):
        raise ValueError("expected a full CLAASP revision")
    positive_values([spec["timeout_seconds"]], "timeout_seconds")
    cores = positive_values(spec["cores"], "cores")
    seeds = positive_values(spec["seeds"], "seeds")
    for field in ("servers", "cases"):
        values = spec[field]
        if not isinstance(values, list) or not values or any(not isinstance(x, str) or not x for x in values):
            raise ValueError(f"{field}: expected a nonempty list of names")
        if len(values) != len(set(values)):
            raise ValueError(f"{field}: duplicate entries")
    if any(server not in SERVERS for server in spec["servers"]):
        raise ValueError(f"known server profiles: {', '.join(SERVERS)}")
    cases = [(name, *read_case(repo, name)) for name in spec["cases"]]
    if len({case.id for _, _, case in cases}) != len(cases):
        raise ValueError("duplicate case IDs")
    if not isinstance(spec["solvers"], list) or not spec["solvers"]:
        raise ValueError("expected a nonempty list of solvers")
    solvers = []
    seen = set()
    for solver in spec["solvers"]:
        check_keys(solver, {"engine", "configuration", "build"}, "solver")
        if any(not isinstance(solver[k], str) or not NAME.fullmatch(solver[k]) for k in ("engine", "configuration")):
            raise ValueError("invalid solver engine or configuration name")
        build = solver["build"]
        common = isinstance(spec.get("schedule"), dict) and "common_weight" in spec["schedule"]
        minizinc_id = common and solver["engine"] in {"chuffed", "cp-sat"} and isinstance(build, str) and (
            re.fullmatch(re.escape(solver["engine"]) + r"@[0-9]+(?:\.[0-9]+)+", build) is not None
        )
        if not isinstance(build, str) or not (SHA1.fullmatch(build) or SHA256.fullmatch(build) or minizinc_id):
            raise ValueError("expected a solver revision, executable SHA-256, or common-weight MiniZinc solver ID")
        key = solver["engine"], solver["configuration"]
        if key in seen:
            raise ValueError(f"duplicate solver configuration {key}")
        seen.add(key)
        solvers.append(solver)
    if "schedule" in spec:
        schedule = spec["schedule"]
        if not isinstance(schedule, dict):
            raise ValueError("schedule must be an object")
        positive_values([schedule.get("shuffle_seed")], "shuffle_seed")
        if "shuffle_cases" in schedule:
            if type(schedule["shuffle_cases"]) is not bool:
                raise ValueError("schedule.shuffle_cases must be a boolean")
            schedule = {key: value for key, value in schedule.items() if key != "shuffle_cases"}
        if "common_weight" not in schedule and len({solver["engine"] for solver in solvers}) != 1:
            raise ValueError("matched scheduling requires one engine")
        if "portfolio" in schedule:
            check_keys(schedule, {"shuffle_seed", "portfolio"}, "portfolio schedule")
            if cores != [32] or spec["servers"] != ["private-epyc"]:
                raise ValueError("the cross-socket timing check requires a 32-core portfolio on the private EPYC platform")
            if "default" not in {solver["configuration"] for solver in solvers}:
                raise ValueError("the cross-socket timing check requires a default configuration")
            portfolio = schedule["portfolio"]
            check_keys(portfolio, {"control_case", "expected_status", "objective", "seeds",
                                   "timeout_seconds", "background_cpu"}, "portfolio")
            control_data, _ = read_case(repo, portfolio["control_case"])
            if not isinstance(control_data.get("input_sha256"), str) or not SHA256.fullmatch(control_data["input_sha256"]):
                raise ValueError("the cross-socket timing check requires a frozen control input")
            control_seeds = positive_values(portfolio["seeds"], "portfolio.seeds")
            if len(control_seeds) != 3:
                raise ValueError("the cross-socket timing check requires three matched control seeds")
            positive_values([portfolio["timeout_seconds"]], "portfolio.timeout_seconds")
            if type(portfolio["background_cpu"]) is not int or portfolio["background_cpu"] < 0:
                raise ValueError("portfolio.background_cpu requires a nonnegative CPU index")
            expected = (("sat", None), ("unsat", None)) if solvers[0]["engine"] == "kissat" else ()
            status, value = portfolio["expected_status"], portfolio["objective"]
            if (status, value) not in expected and (
                solvers[0]["engine"] != "open-wbo" or status != "optimal" or type(value) is not int or value < 0
            ):
                raise ValueError("portfolio control answer is incompatible with its solver")
        elif "common_weight" in schedule:
            check_keys(schedule, {"shuffle_seed", "timer_sha256", "common_weight"}, "common-weight schedule")
            if cores != [1] or spec["servers"] != ["private-epyc"] or seeds != [1]:
                raise ValueError("common-weight campaigns require one core, seed 1, and the private EPYC profile")
            if not isinstance(schedule["timer_sha256"], str) or not SHA256.fullmatch(schedule["timer_sha256"]):
                raise ValueError("expected a timer SHA-256")
            protocol = schedule["common_weight"]
            check_keys(protocol, {"control_case", "control_timeout_seconds"}, "common-weight protocol")
            _, control = read_case(repo, protocol["control_case"])
            if control.goal != "minimize_trail_weight":
                raise ValueError("common-weight control must minimize trail weight")
            positive_values([protocol["control_timeout_seconds"]], "control_timeout_seconds")
            if any(s["configuration"] != "default" for s in solvers):
                raise ValueError("common-weight campaigns support the default configuration")
        else:
            check_keys({key: value for key, value in schedule.items() if key != "budget_seconds"},
                       {"shuffle_seed", "timer_sha256"}, "schedule")
            if not isinstance(schedule["timer_sha256"], str) or not SHA256.fullmatch(schedule["timer_sha256"]):
                raise ValueError("expected a timer SHA-256")
            if cores != [1]:
                raise ValueError("one-core matched scheduling requires one core")
            if "budget_seconds" in schedule:
                positive_values([schedule["budget_seconds"]], "budget_seconds")
                if schedule["budget_seconds"] <= (spec["timeout_seconds"] + 4) * len(solvers) + 10:
                    raise ValueError("campaign budget must accommodate a complete matched block")
    trials = []
    for (name, source, case), solver, server, core in product(cases, solvers, spec["servers"], cores):
        settings = {"case_id": case.id, "case_sha256": stable_id(source), "solver": solver,
                    "claasp_revision": spec["claasp_revision"], "server": server, "cores": core,
                    "timeout_seconds": spec["timeout_seconds"]}
        portfolio = spec.get("schedule", {}).get("portfolio")
        if portfolio:
            settings["portfolio"] = portfolio
        if common:
            settings["common_weight"] = spec["schedule"]["common_weight"]
        config_id = stable_id(settings)
        for attempt, seed in enumerate(seeds, 1):
            trials.append(describe_trial(settings, name, source, attempt, seed, settings_id=config_id))
    return spec, trials
