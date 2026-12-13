"""Result serialization and aggregation helpers."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import median
from typing import Any, Iterable

from schemas.schema import validate_result


def sha256_file(path):
    # The containers ship Python 3.10.
    with path.open("rb") as stream:
        digest = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")


def append_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for record in records:
            validate_result(record)
            handle.write(json.dumps(record, sort_keys=True, allow_nan=False))
            handle.write("\n")


def load_result_records(path: Path) -> list[dict[str, Any]]:
    from schemas.schema import SchemaError
    files = [path] if path.is_file() else sorted(path.rglob("*.jsonl")) + sorted(path.rglob("*.json"))
    records: list[dict[str, Any]] = []
    for file_path in files:
        if file_path.suffix == ".jsonl":
            with file_path.open("r", encoding="utf-8") as handle:
                for lineno, line in enumerate(handle, 1):
                    if line.strip():
                        record = json.loads(line)
                        try:
                            validate_result(record)
                        except SchemaError as exc:
                            print(f"WARNING: skipping invalid record in {file_path}:{lineno}: {exc}")
                            continue
                        records.append(record)
        elif file_path.name != "summary.json":
            with file_path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            items = data if isinstance(data, list) else [data]
            for record in items:
                try:
                    validate_result(record)
                except SchemaError as exc:
                    print(f"WARNING: skipping invalid record in {file_path}: {exc}")
                    continue
                records.append(record)
    return records


NOT_RECORDED = "Not recorded"
NOT_APPLICABLE = "Not applicable"

OPTIMIZATION_GOALS = {"minimize_trail_weight", "minimize_active_sboxes", "prove_bound"}
TIMING_FIELDS = (
    "wall_time_seconds", "build_time_seconds", "solve_time_seconds",
    "time_to_first_solution_seconds", "proof_time_seconds", "enumeration_time_seconds",
)
MEMORY_FIELDS = (
    ("process_peak_rss_kib", "Process peak RSS", "KiB"),
    ("portfolio_sampled_peak_rss_kib", "Sampled portfolio peak RSS", "KiB"),
    ("peak_memory_mb", "Legacy memory", "MB"),
)


def recorded_value(value, missing=NOT_RECORDED):
    return missing if value is None or isinstance(value, str) and not value.strip() else value


def reported_values(record: dict[str, Any]) -> dict[str, Any]:
    """A consistent view of shared measurements, leaving the original evidence intact."""
    timing = record["timing"]
    goal, status = record.get("goal"), record["status"]
    verification = record.get("verification") or {}
    witness = verification.get("witness") or {}
    solver = record.get("solver_output") or {}
    resources = record.get("resources") or {}
    provenance = record.get("provenance") or {}
    reproduction = record.get("reproduction") or {}

    missing_times = {
        "time_to_first_solution_seconds": NOT_APPLICABLE if status == "unsat" else NOT_RECORDED,
        "proof_time_seconds": NOT_APPLICABLE if status == "timeout" or (
            status == "sat" and goal not in OPTIMIZATION_GOALS
        ) else NOT_RECORDED,
        "enumeration_time_seconds": NOT_APPLICABLE if goal and goal != "enumerate_trails" else NOT_RECORDED,
    }
    values = {field: recorded_value(timing.get(field), missing_times.get(field, NOT_RECORDED))
              for field in TIMING_FIELDS}
    objective = witness.get("objective")
    if objective is None and goal == "prove_bound" and status == "sat":
        objective = solver.get("total_weight")
    values["objective"] = recorded_value(
        objective, NOT_APPLICABLE if (goal and goal not in OPTIMIZATION_GOALS) or status == "unsat" else NOT_RECORDED)
    if goal == "decide_weight_threshold" and record.get("analysis") == "linear":
        # The verified weight of an individual trail is not an optimization objective.
        values["objective"] = NOT_APPLICABLE
    values["lower_bound"] = recorded_value(
        verification.get("lower_bound"), NOT_APPLICABLE if goal and goal not in OPTIMIZATION_GOALS else NOT_RECORDED)
    values["witness_checked"] = recorded_value(
        witness.get("valid"), NOT_APPLICABLE if status == "unsat" else NOT_RECORDED)
    values["input_sha256"] = recorded_value(
        provenance.get("input_sha256") or provenance.get("staged_input_sha256") or reproduction.get("input_sha256"))
    values["error"] = recorded_value(
        record.get("error") or verification.get("error"),
        NOT_APPLICABLE if status in {"optimum", "sat", "unsat"} else NOT_RECORDED)

    # Each recorded kind retains its original scope and unit.
    memory = next(((resources[field], kind, unit) for field, kind, unit in MEMORY_FIELDS
                   if resources.get(field) is not None),
                  (NOT_RECORDED, NOT_RECORDED, NOT_RECORDED))
    values["peak_memory"], values["memory_kind"], values["memory_unit"] = memory
    return values


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    status_counts = Counter(record["status"] for record in records)
    durations = [
        record["timing"].get("wall_time_seconds")
        for record in records
        if isinstance(record["timing"].get("wall_time_seconds"), (int, float))
    ]
    fastest = min(
        (record for record in records if isinstance(record["timing"].get("wall_time_seconds"), (int, float))),
        key=lambda record: record["timing"]["wall_time_seconds"],
        default=None,
    )
    grouped: dict[str, dict[str, Any]] = {}
    for field_name in ["primitive", "primitive_family", "goal", "analysis", "model_family", "solver"]:
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in records:
            key = record["execution"].get("solver") if field_name == "solver" else record.get(field_name)
            buckets[str(key)].append(record)
        grouped[field_name] = {
            key: {
                "count": len(items),
                "status_counts": dict(Counter(item["status"] for item in items)),
                "best_wall_time_seconds": min(
                    (
                        item["timing"].get("wall_time_seconds")
                        for item in items
                        if isinstance(item["timing"].get("wall_time_seconds"), (int, float))
                    ),
                    default=None,
                ),
            }
            for key, items in sorted(buckets.items())
        }
    return {
        "count": len(records),
        "status_counts": dict(status_counts),
        "best_wall_time_seconds": min(durations) if durations else None,
        "median_wall_time_seconds": median(durations) if durations else None,
        "fastest_benchmark_id": fastest["benchmark_id"] if fastest else None,
        "groups": grouped,
    }
