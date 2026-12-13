"""Human-readable benchmark reports."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.results import NOT_RECORDED, load_result_records, reported_values, summarize


def _fmt_seconds(value: object) -> str:
    return f"{value:.3f}s" if isinstance(value, (int, float)) else _fmt_value(value)


def _fmt_value(value: Any) -> str:
    if value is None or value == "":
        return NOT_RECORDED
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.3f}"
    if isinstance(value, dict):
        if not value:
            return NOT_RECORDED
        return ", ".join(f"{key}={_fmt_value(item)}" for key, item in sorted(value.items()))
    if isinstance(value, list):
        return "[" + ", ".join(_fmt_value(item) for item in value) + "]"
    return str(value)


def _fmt_memory(values: dict[str, Any]) -> str:
    value = values["peak_memory"]
    if not isinstance(value, (int, float)):
        return _fmt_value(value)
    unit = values["memory_unit"]
    if unit == "KiB":
        value, unit = value / 1024, "MiB"
    return f"{value:.1f} {unit} ({values['memory_kind']})"


def _fmt_arch(execution: dict[str, Any]) -> str:
    machine = execution.get("machine", {})
    cpu = machine.get("cpu_model") or machine.get("processor") or machine.get("machine") or execution.get("host")
    cores = execution.get("num_threads") or machine.get("usable_cpu_count") or machine.get("cpu_count")
    return f"{_fmt_value(cpu)}; cores={_fmt_value(cores)}; {_fmt_value(machine.get('platform') or machine.get('machine'))}"


def _fmt_cipher_parameters(cipher: dict[str, Any]) -> str:
    parameters = dict(cipher.get("parameters") or {})
    for key in ["number_of_rounds", "block_bit_size", "key_bit_size", "state_bit_size"]:
        value = cipher.get(key)
        if value is not None:
            parameters.setdefault(key, value)
    return _fmt_value(parameters)


def markdown_report(results_dir: Path) -> str:
    records = load_result_records(results_dir)
    summary = summarize(records)
    lines = [
        "# CLAASP Benchmark Report",
        "",
        f"Benchmarks: {summary['count']}",
        f"Statuses: {summary['status_counts']}",
        f"Best wall time: {_fmt_seconds(summary['best_wall_time_seconds'])}",
        f"Median wall time: {_fmt_seconds(summary['median_wall_time_seconds'])}",
        "",
        "| Benchmark | Run date | Tier | Campaign | Primitive | Cipher Parameters | Architecture | CLAASP Method | Goal | Analysis | Model | Solver | Solver Version | Solver Options | Status | Workers | Objective | Lower bound | Witness checked | Build | Solve | First solution | Proof | Wall | Peak memory | Model Size | CLAASP Output | Solver Output | Error | Artifacts |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---|---|---|---|---|---|",
    ]
    for record in sorted(records, key=lambda item: item["benchmark_id"]):
        execution = record["execution"]
        cipher = record.get("cipher", {})
        model = record.get("model", {})
        values = reported_values(record)
        lines.append(
            "| {benchmark} | {date} | {tier} | {campaign} | {primitive} | {params} | {arch} | {method} | {goal} | {analysis} | {model_family} | {solver} | "
            "{solver_version} | {solver_options} | {status} | {cores} | {objective} | {bound} | {checked} | {build} | {solve} | {first} | {proof} | {wall} | {memory} | {model_size} | {claasp_output} | {solver_output} | "
            "{error} | {artifacts} |".format(
                benchmark=record.get("benchmark_name") or record["benchmark_id"],
                date=(record.get("started_at") or record.get("created_at") or "")[:10] or NOT_RECORDED,
                tier=record["tier"],
                campaign=_fmt_value(record.get("campaign")),
                primitive=record["primitive"],
                params=_fmt_cipher_parameters(cipher),
                arch=_fmt_arch(execution),
                method=_fmt_value(execution.get("claasp_method")),
                goal=record["goal"],
                analysis=record["analysis"],
                model_family=record.get("model_family"),
                solver=execution["solver"],
                solver_version=_fmt_value(record.get("solver_output", {}).get("solver_version")),
                solver_options=_fmt_value(
                    {
                        "executable": record.get("solver_output", {}).get("solver_executable"),
                        "options": record.get("solver_output", {}).get("solver_options"),
                        "selector": record.get("solver_output", {}).get("solver_selector"),
                        "format": record.get("solver_output", {}).get("solver_command_format"),
                    }
                ),
                status=record["status"],
                cores=_fmt_value(execution.get("observed_threads")),
                objective=_fmt_value(values["objective"]),
                bound=_fmt_value(values["lower_bound"]),
                checked=_fmt_value(values["witness_checked"]),
                build=_fmt_seconds(values["build_time_seconds"]),
                solve=_fmt_seconds(values["solve_time_seconds"]),
                first=_fmt_seconds(values["time_to_first_solution_seconds"]),
                proof=_fmt_seconds(values["proof_time_seconds"]),
                wall=_fmt_seconds(values["wall_time_seconds"]),
                memory=_fmt_memory(values),
                model_size=_fmt_value(model),
                claasp_output=_fmt_value(record.get("claasp_output", {})),
                solver_output=_fmt_value(record.get("solver_output", {})),
                error=_fmt_value(values["error"]),
                artifacts=_fmt_value(record.get("artifacts", {})),
            )
        )
    return "\n".join(lines) + "\n"
