#!/usr/bin/env python3
"""Audit a local snapshot of the balanced pilot, including in-progress checkpoints."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.claasp_bench.balanced_paper import FAMILIES, objective
from scripts.claasp_bench.option_screen import sha256_file, verify_witness
from schemas.schema import validate_result


def audit(snapshots, staged, require_complete):
    plan = json.loads((staged / "plan.json").read_text())
    cases = {c["id"]: c for c in plan["cases"]}
    expected = {(case, solver) for case in cases for solver in FAMILIES}
    found = set()
    models = {}
    results = []
    for slot in (1, 3):
        folder = snapshots / f"slot{slot}"
        path = folder / "checkpoint.json"
        if not path.exists():
            continue
        checkpoint = json.loads(path.read_text())
        for row in checkpoint["results"]:
            validate_result(row)
            case = cases[row["benchmark_id"]]
            engine = row["execution"]["solver"]
            key = case["id"], engine
            tag = case["source_case"]
            trial = folder / "runs" / tag / "1" / engine
            recorded = json.loads((trial / "result.json").read_text())
            if (case["host_slot"] != slot or key in found or row != recorded
                    or engine not in FAMILIES or row["model_family"] != FAMILIES[engine]
                    or row["claasp"]["revision"] != plan["claasp_revision"]
                    or row["execution"]["affinity"] != [20] or row["execution"]["timeout_seconds"] != 300):
                raise ValueError(f"{tag}/{engine}: invalid record or provenance")
            if tag not in models:
                source = staged / "cases" / tag
                if any(sha256_file(source / name) != digest for name, digest in case["hashes"].items()):
                    raise ValueError(f"{tag}: model hash mismatch")
                weights = Counter(json.loads((source / "objective.json").read_text())["dimacs_ids"])
                models[tag] = source, weights
            source, weights = models[tag]
            verification = row["verification"]
            witness = verification["witness"]
            if witness:
                assignment = json.loads((trial / "witness.json").read_text())
                verify_witness(source / "model.cnf", assignment, None)
                if abs(objective(assignment, weights) - witness["objective"]) > 1e-6:
                    raise ValueError(f"{tag}/{engine}: objective mismatch")
            if row["status"] == "optimum" and (
                not witness or not witness["valid"] or not verification["matches_reference_optimum"]
                or not all(abs(value - case["reference_optimum"]) <= 1e-6
                           for value in (witness["objective"], verification["lower_bound"]))
            ):
                raise ValueError(f"{tag}/{engine}: optimum mismatch")
            found.add(key)
            results.append(row)
    if require_complete and found != expected:
        raise ValueError(f"only {len(found)} of {len(expected)} expected trials are available")
    return results, len(expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("snapshots", "staged", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args()
    rows, count = audit(args.snapshots, args.staged, args.require_complete)
    temporary = args.output.with_suffix(".tmp")
    temporary.write_text("".join(json.dumps(row, sort_keys=True, allow_nan=False) + "\n" for row in rows))
    temporary.replace(args.output)
    print(f"Audited {len(rows)} of {count} planned trials")


if __name__ == "__main__":
    main()
