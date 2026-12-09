"""Collect native process RSS and sampled concurrent worker RSS from raw logs."""

import json
from pathlib import Path
import re


def _gnu_time_peaks(paths):
    for path in paths:
        if path.is_file():
            match = re.search(r"^max_rss_kib=(\d+)$", path.read_text(), re.MULTILINE)
            if match and int(match[1]) > 0:
                yield int(match[1])


def collect_peak_memory(trial: Path, engine: str, core_budget: int) -> dict[str, int]:
    """Return a peak with its measurement method encoded in the field name."""
    portfolios = (trial / "portfolio", *sorted(trial.glob("q*/portfolio")))
    if any(path.is_dir() for path in portfolios):
        if core_budget == 1:
            maximum = max(_gnu_time_peaks(path / "worker-00.time" for path in portfolios), default=0)
            return {"process_peak_rss_kib": maximum} if maximum else {}
        samples = []
        for directory in portfolios:
            report = directory / "result.json"
            if report.is_file():
                data = json.loads(report.read_text())
                peak = data.get("sampled_peak_sum_solver_rss_kib")
                if len(data.get("workers", ())) == core_budget and type(peak) is int and peak > 0:
                    samples.append(peak)
        return {"portfolio_sampled_peak_rss_kib": max(samples)} if samples else {}
    maximum = max(_gnu_time_peaks((trial / engine / "resource.txt", trial / "resource.txt")), default=0)
    return {"process_peak_rss_kib": maximum} if maximum else {}
