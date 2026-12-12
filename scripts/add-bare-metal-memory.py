"""Backfill peak-memory fields from matched native trial logs."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.claasp_bench.peak_memory import collect_peak_memory
from scripts.claasp_bench.results import load_result_records


def record_key(record):
    run = record["execution"]
    return (record["benchmark_id"], run["solver"], run.get("num_threads"), run.get("repeat"),
            record.get("started_at"), record["status"], record["timing"].get("wall_time_seconds"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result_file", type=Path, help="published or local result JSONL to enrich")
    parser.add_argument("run_roots", type=Path, nargs="+", help="raw native runner output directories")
    args = parser.parse_args()
    raw = defaultdict(list)
    for root in args.run_roots:
        aggregate = root / "results.jsonl"
        for record in load_result_records(aggregate):
            run = record["execution"]
            trial = root / record["benchmark_id"] / f'{run["solver"]}-{run["num_threads"]:02d}c-r{run["repeat"]}'
            raw[record_key(record)].append((record, trial))

    counts = Counter()
    measured = Counter()
    records = load_result_records(args.result_file)
    lines = args.result_file.read_text().splitlines()
    if not records or len(records) != sum(bool(line.strip()) for line in lines):
        parser.error("expected a JSONL file with only valid result records")
    for record in records:
        run = record["execution"]
        matching = []
        for source, trial in raw.get(record_key(record), []):
            keys = ("source_case", "source_lp_sha256", "input_sha256")
            if any(record["provenance"].get(key) != source["provenance"].get(key) for key in keys):
                continue
            matching.append(collect_peak_memory(trial, run["solver"], run["num_threads"]))
        # Publish a value only if matched raw copies agree.
        values = [item for item in matching if item]
        if values and all(item == values[0] for item in values):
            record["resources"] = {**(record.get("resources") or {}), **values[0]}
            measured.update(values[0].keys())
        counts["matched" if matching else "unmatched"] += 1
    temp = args.result_file.with_suffix(".tmp")
    temp.write_text("".join(json.dumps(row, sort_keys=True, allow_nan=False) + "\n" for row in records))
    temp.replace(args.result_file)
    print(args.result_file, dict(counts), dict(measured))


if __name__ == "__main__":
    main()
