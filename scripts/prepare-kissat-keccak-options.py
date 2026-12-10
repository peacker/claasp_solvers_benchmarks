#!/usr/bin/env python3
"""Freeze the budgeted Kissat comparison on Keccak-800 weight thresholds."""

import argparse
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from claasp.primitives import Keccak
from claasp.representations.constraints.sat.exporters import DimacsExporter
from claasp.representations.constraints.sat.trails import WordXorLinearSATModel

from claasp_bench.option_screen import sha256_file, write_json

CAMPAIGN = "kissat_keccak_options"
THRESHOLDS = (12, 14, 16, 18, 20, 22)


def prepare(root, screen, timer, previous):
    models = root / "models"
    binaries = root / "bin"
    models.mkdir(parents=True)
    binaries.mkdir()
    shutil.copy2(screen / "kissat" / "bin" / "kissat", binaries / "kissat")
    shutil.copy2(timer, binaries / "gnu-time")
    shutil.copytree(REPO / "claasp_bench", root / "claasp_bench",
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy2(REPO / "scripts/run-option-screen.sh", root)
    manifests = REPO / "benchmarks" / "kissat-keccak-options"
    manifests.mkdir(exist_ok=True)
    cases = []
    for rounds in (3, 4):
        for weight in THRESHOLDS:
            tag = f"keccak800-{rounds}r-w{weight:02d}"
            model = WordXorLinearSATModel(Keccak(rounds, 32), nonzero_input="plaintext", maximum_weight=weight)
            formula = model.cnf_formula()
            source = models / f"{tag}.cnf"
            source.write_text(DimacsExporter().export(formula, include_variable_map=False), encoding="ascii")
            digest = sha256_file(source)
            prior = previous / tag / "model.cnf"
            verified_export = prior.exists()
            if verified_export and digest != sha256_file(prior):
                raise ValueError(f"{tag} does not reproduce the previously staged CNF")
            parameters = {"variant": "keccak800", "number_of_rounds": rounds, "state_bit_size": 800,
                          "construction": "SPN", "nonlinear_operations": ["and"], "endpoints": "free",
                          "input_condition": "nonzero", "weight_limit": weight,
                          "weight_definition": "negative_log2_absolute_correlation"}
            public = {"primitive": "Keccak-800", "primitive_family": "permutation", "analysis": "linear",
                      "goal": "decide_weight_threshold", "tier": "extended", "parameters": parameters}
            identifier = f"{CAMPAIGN}_{tag}"
            expected = "sat" if rounds == 3 and weight in (14, 22) else None
            cases.append({**public, "id": tag, "manifest_id": identifier, "sha256": digest,
                          "matches_previous_export": verified_export, "expected_status": expected})
            write_json(manifests / f"keccak800_linear_decide_threshold_r{rounds}s800w{weight}_sat.json",
                       {**public, "id": identifier, "campaign": CAMPAIGN, "input_sha256": digest,
                        "execution": {"runner": "container", "kind": "staged_model", "solver": "kissat",
                                      "source_case": tag, "num_threads": 1, "timeout_seconds": 300,
                                      "expected_status": expected}})
            print(tag, formula.variable_count, formula.clause_count, "reproduced" if verified_export else "new",
                  flush=True)
    write_json(root / "plan.json", {
        "campaign": CAMPAIGN, "solver": "kissat", "configurations": ["default", "sat", "unsat"],
        "budget_seconds": 9 * 3600, "seeds": [2 + 32 * index for index in range(16)], "cases": cases,
        "binary_sha256": sha256_file(binaries / "kissat"),
        "claasp_revision": (REPO / "CLAASP_REVISION").read_text().strip(),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("root", "screen", "timer", "previous"):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    prepare(args.root, args.screen, args.timer, args.previous)
