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


STAGED_SIZES = {
    "CRAFT": {"block_bit_size": 64, "key_bit_size": 128, "tweak_bit_size": 64},
    "Midori": {"block_bit_size": 64, "key_bit_size": 128},
    "Speck-32/64": {"block_bit_size": 32, "key_bit_size": 64},
    "Keccak-800": {"state_bit_size": 800},
}

CAMPAIGNS = {
    "historical": "craft08_baseline",
    "pilot": "pilot",
    "epyc2_followup": "epyc2_followup",
    "maxsat_primary": "maxsat_primary",
    "maxsat_overnight": "maxsat_overnight",
}


def annotate_epyc2(record: dict) -> dict:
    """Fill reporting fields without changing the stable run or model identifiers."""
    source = record["provenance"]["source_case"]
    tier = "smoke" if source == "craft-08" else "extended"
    record.setdefault("campaign", CAMPAIGNS.get(record["tier"], record["tier"]))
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
    execution = record["execution"]
    solver = execution["solver"].replace("-", "_")
    record["benchmark_name"] = "_".join(
        [tier, primitive, analysis, task, "".join(sizes) or source.replace("-", "_"),
         record["model_family"].lower(), solver]
    )
    return record
