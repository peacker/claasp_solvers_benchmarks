#!/usr/bin/env python3
"""Freeze the approved option screens from previously exported CLAASP inputs."""

import argparse
import json
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.claasp_bench.maxsat import write_wcnf
from scripts.claasp_bench.option_screen import cases_suffix, sha256_file, write_json

KISSAT_COMMIT = "8af8e56f174b778aef3aa45af9f739b2a5f492c2"


def manifest_file(folder, filename):
    return json.loads((REPO / "benchmarks" / folder / filename).read_text())


def reference_cases():
    rows = {}
    for path in sorted((REPO / "benchmarks/trail-comparison-01").glob("*.json")):
        for row in json.loads(path.read_text()):
            run = row["execution"]
            if run["num_threads"] == 1:
                rows[run["source_case"]] = row
    return rows


def case_rows(solver, core_models, earlier_models, overnight_models):
    reference = reference_cases()
    goal = "decide_weight_threshold" if solver == "kissat" else "minimize_trail_weight"
    for case_id, row in sorted(reference.items()):
        if row["goal"] == goal:
            yield case_id, core_models / case_id, None, row
    if solver == "kissat":
        for limit in (17, 18):
            manifest = manifest_file("pilot", f"speck_differential_decide_threshold_r7b32k64w{limit}_all_models.json")
            yield f"speck-07-w{limit}", earlier_models / "speck-07", limit, manifest
        manifest = manifest_file("pilot", "keccak800_linear_decide_threshold_r3s800w22_all_models.json")
        yield "keccak800-3r-w22", earlier_models / "keccak800-3r-w22", None, manifest
    else:
        for rounds in (5, 7, 8):
            case_id = f"speck-{rounds:02d}"
            models = overnight_models if rounds == 8 else earlier_models
            folder = "maxsat-overnight" if rounds == 8 else "maxsat-primary"
            manifest = manifest_file(folder, f"speck_differential_find_optimal_r{rounds}b32k64_all_models.json")
            yield case_id, models / case_id, None, manifest


def prepare(root, solver, core_models, earlier_models, overnight_models, threshold_script):
    binary = root / "bin" / solver
    suffix = cases_suffix(solver)
    (root / "models").mkdir(exist_ok=True)
    cases = []
    for case_id, folder, limit, manifest in case_rows(solver, core_models, earlier_models, overnight_models):
        source = folder / "model.cnf"
        output = root / "models" / f"{case_id}.{suffix}"
        case = {"id": case_id, "source_cnf_sha256": sha256_file(source)}
        objective = folder / "objective.json"
        if solver == "open-wbo":
            variables = json.loads(objective.read_text())["dimacs_ids"]
            write_wcnf(source, variables, output)
            case["source_objective_sha256"] = sha256_file(objective)
        elif limit is not None:
            import runpy
            runpy.run_path(str(threshold_script))["render"](source, output, limit)
            case.update(threshold=limit, source_objective_sha256=sha256_file(objective))
        else:
            shutil.copyfile(source, output)
        for key in ("primitive", "primitive_family", "goal", "analysis", "parameters", "tier"):
            case[key] = manifest[key]
        case["manifest_id"] = manifest["id"]
        case["expected_status"] = manifest["execution"].get("expected_status")
        cases.append({**case, "sha256": sha256_file(output)})
    if len(cases) != 12:
        raise ValueError(f"screen should include 12 {solver} cases, got {len(cases)}")
    write_json(root / "plan.json", {
        "solver": solver, "binary_sha256": sha256_file(binary),
        "binary_provenance": (
            f"Kissat 4.0.4 release commit {KISSAT_COMMIT}" if solver == "kissat"
            else "Open-WBO executable from the MaxSAT Evaluation 2026 WMaxCDCL submission"
        ),
        "claasp_revision": (REPO / "CLAASP_REVISION").read_text().strip(),
        "cases": cases,
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("solver", choices=["kissat", "open-wbo"])
    for option in ("core_models", "earlier_models", "overnight_models", "threshold_script"):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    prepare(args.root, args.solver, args.core_models, args.earlier_models,
            args.overnight_models, args.threshold_script)
