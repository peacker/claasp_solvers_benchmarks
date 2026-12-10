"""Stable reporting metadata for benchmark runs."""

from functools import lru_cache
import os
from pathlib import Path
import platform
import re


@lru_cache(maxsize=1)
def machine_metadata() -> dict:
    cpu_model = platform.processor() or None
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    return {
        "cpu_model": cpu_model,
        "cpu_count": os.cpu_count(),
        "machine": platform.machine(),
        "node": platform.node(),
        "platform": platform.platform(),
        "processor": platform.processor() or None,
        "system": platform.system(),
        "usable_cpu_count": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
        "python": platform.python_version(),
    }


BARE_METAL_RUNNER = "bare_metal"
BARE_METAL_PLATFORM = "AMD EPYC 7763 bare metal"
CONTAINER_PLATFORM = "AMD EPYC 7763 container"


STAGED_SIZES = {
    "CRAFT": {"block_bit_size": 64, "key_bit_size": 128, "tweak_bit_size": 64},
    "Midori": {"block_bit_size": 64, "key_bit_size": 128},
    "Speck-32/64": {"block_bit_size": 32, "key_bit_size": 64},
    "Keccak-800": {"state_bit_size": 800},
}

CAMPAIGNS = {
    "historical": "craft08_baseline",
    "pilot": "pilot",
    "maxsat_primary": "maxsat_primary",
    "maxsat_overnight": "maxsat_overnight",
}


def annotate_bare_metal(record: dict) -> dict:
    """Fill reporting fields without changing the stable run or model identifiers."""
    source = record["provenance"]["source_case"]
    tier = "smoke" if source == "craft-08" else "extended"
    execution = record["execution"]
    host = execution.get("host")
    original_runner = execution.get("runner")
    old_prefix = host if host and host == original_runner else None
    execution["runner"] = BARE_METAL_RUNNER
    execution["host"] = BARE_METAL_PLATFORM
    if execution.get("machine"):
        execution["machine"] = {**execution["machine"], "node": BARE_METAL_PLATFORM}

    record.setdefault("campaign", CAMPAIGNS.get(record["tier"], record["tier"]))
    if old_prefix:
        if record["campaign"] == f"{old_prefix}_followup":
            record["campaign"] = "bare_metal_followup"
        protocol = execution.get("protocol", "")
        if protocol.startswith(f"{old_prefix}-"):
            execution["protocol"] = "bare-metal" + protocol[len(old_prefix):]
        date_source = record.get("run_date_source", "")
        if date_source.lower().startswith(f"{old_prefix.lower()} "):
            record["run_date_source"] = "Bare-metal" + date_source[len(old_prefix):]
    if host and host != BARE_METAL_PLATFORM:
        # Native errors may contain a hostname from the solver or the launcher.
        private_host = re.compile(rf"(?<![\w-]){re.escape(host)}(?![\w-])", re.IGNORECASE)
        for section in (record, record.get("verification", {})):
            if isinstance(section.get("error"), str):
                section["error"] = private_host.sub(BARE_METAL_PLATFORM, section["error"])
    record["tier"] = tier
    parameters = record["parameters"]
    for key, size in STAGED_SIZES.get(record["primitive"], {}).items():
        parameters.setdefault(key, size)
    record.setdefault("cipher", {}).setdefault("parameters", {}).update(parameters)

    primitive = re.sub(r"[^a-z0-9]+", "_", record["primitive"].lower()).strip("_")
    analysis = {"differential": "xor_differential", "linear": "xor_linear"}.get(
        record["analysis"], record["analysis"])
    task = {
        "minimize_trail_weight": "find_minimum_weight",
        "minimize_active_sboxes": "find_minimum_active_sboxes",
        "decide_weight_threshold": "decide_weight_at_most",
    }.get(record["goal"], record["goal"])
    sizes = [f"{prefix}{parameters[key]}" for key, prefix in (
        ("number_of_rounds", "r"), ("block_bit_size", "b"), ("key_bit_size", "k"),
        ("state_bit_size", "s"), ("weight_limit", "w")) if key in parameters]
    solver = execution["solver"].replace("-", "_")
    record["benchmark_name"] = "_".join(
        [tier, primitive, analysis, task, "".join(sizes) or source.replace("-", "_"),
         record["model_family"].lower(), solver]
    )
    return record
