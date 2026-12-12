"""Audit and import AMD EPYC 7763 bare metal one-core MaxSAT snapshots into the dashboard."""

import argparse
from collections import defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.claasp_bench.metadata import BARE_METAL_RUNNER, annotate_bare_metal
from scripts.claasp_bench.loader import load_benchmarks
from scripts.claasp_bench.results import append_jsonl, load_result_records


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="directory with primary/ and extension/ results")
    parser.add_argument("checksums", type=Path, help="AMD EPYC 7763 bare metal MODEL-SHA256SUMS")
    parser.add_argument("--cpu", type=int, required=True)
    args = parser.parse_args()

    pin = Path("CLAASP_REVISION").read_text().strip()
    published = Path("results/verified")
    checksums = {name: digest for digest, name in
                 (line.split(maxsplit=1) for line in args.checksums.read_text().splitlines())}
    objectives = defaultdict(set)
    existing = {}
    for row in load_result_records(published):
        run = row["execution"]
        existing[(row["benchmark_id"], run.get("solver"), run.get("repeat"))] = row
        if row["status"] == "optimum" and row.get("verification", {}).get("witness", {}).get("valid"):
            objectives[row["provenance"]["source_case"]].add(row["verification"]["witness"]["objective"])

    updates = {}
    for phase, name in (("primary", "primary"), ("extension", "overnight")):
        path = args.snapshot / phase / "results.jsonl"
        if not path.is_file():
            continue
        cases = {case.id: case for case in load_benchmarks(Path(f"benchmarks/maxsat-{name}"))}
        records = load_result_records(path)
        seen = set()
        for row in records:
            case = cases[row["benchmark_id"]]
            run = row["execution"]
            provenance = row["provenance"]
            verify = row["verification"]
            key = (case.id, run["solver"], run["repeat"])
            check(key not in seen and run["solver"] in case.execution.task["engines"], f"invalid trial {key}")
            seen.add(key)
            legacy_native = run.get("host") and run["runner"] == run["host"]
            check(row["claasp"]["revision"] == pin and (run["runner"] == BARE_METAL_RUNNER or legacy_native),
                  f"invalid provenance for {key}")
            check(run["num_threads"] == 1 and run["affinity"] == [args.cpu]
                  and run["timeout_seconds"] == 300, f"unexpected compute budget for {key}")
            source = case.execution.task["source_case"]
            check(provenance["source_case"] == source and provenance["source_lp_sha256"]
                  == checksums[f"claasp/{source}/model.lp"], f"unexpected model for {key}")
            if row["status"] == "optimum":
                witness = verify.get("witness")
                check(witness and witness["valid"] and abs(witness["objective"] - verify["lower_bound"]) <= 1e-6,
                      f"invalid optimum for {key}")
                objectives[source].add(witness["objective"])
            run["protocol"] = "bare-metal-v5-maxsat-300s"
            prior = existing.get(key, {})
            if not run.get("machine") and prior.get("execution", {}).get("machine"):
                run["machine"] = prior["execution"]["machine"]
            annotate_bare_metal(row)
        updates[published / f"bare-metal-maxsat-{name}-v5.jsonl"] = records

    check(all(len(values) == 1 for values in objectives.values()), "conflicting verified optimum claims")
    for destination, records in updates.items():
        temporary = destination.with_suffix(".tmp")
        temporary.unlink(missing_ok=True)
        append_jsonl(temporary, records)
        temporary.replace(destination)
        print(f"Imported {len(records)} rows into {destination}")


if __name__ == "__main__":
    main()
