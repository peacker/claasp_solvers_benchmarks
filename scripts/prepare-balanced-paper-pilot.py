#!/usr/bin/env python3
"""Freeze exact common-formulation inputs for the first balanced paper pilot."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import shutil
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts.claasp_bench.maxsat import write_wcnf
from scripts.claasp_bench.option_screen import sha256_file, write_json

CAMPAIGN = "paper_balanced_01"
SOURCES = {
    "present-80-linear-07r": (1, 12, "open-wbo", 23.23),
    "simon-32-64-differential-10r": (1, 26, "gurobi", 35.45),
    "ascon-linear-02r": (1, 4, "gurobi", 108.62),
    "present-80-differential-07r": (3, 28, "open-wbo", 118.51),
    "simon-32-64-linear-10r": (3, 13, "scip", 25.12),
    "speck-07": (3, 18, "open-wbo", 25.56),
}
CONTROL = "ascon-linear-02r-fixed"


def existing_manifests():
    result = {}
    for group in ("trail-comparison-01", "maxsat-primary"):
        for file in (REPO / "benchmarks" / group).glob("*.json"):
            records = json.loads(file.read_text())
            for row in records if isinstance(records, list) else [records]:
                if row["execution"]["num_threads"] == 1 and row["goal"] == "minimize_trail_weight":
                    result[row["execution"]["source_case"]] = row
    return result


def materialize(root, source, tag):
    dst = root / "cases" / tag
    dst.mkdir(parents=True, exist_ok=True)
    for name in ("model.cnf", "model.mzn", "model.lp", "objective.json"):
        shutil.copyfile(source / name, dst / name)
    objective = json.loads((dst / "objective.json").read_text())
    mzn = (dst / "model.mzn").read_text()
    names = re.findall(r"(?m)^var bool: v_(\w+);$", mzn)
    count = write_wcnf(dst / "model.cnf", objective["dimacs_ids"], dst / "model.wcnf")
    cp_objective = re.findall(r"bool2int\(v_(\w+)\)", mzn.rsplit("solve minimize", 1)[-1])
    if (len(names) != count or len(set(names)) != count
            or Counter(names[i - 1] for i in objective["dimacs_ids"]) != Counter(objective["variables"])
            or Counter(cp_objective) != Counter(objective["variables"])):
        raise ValueError(f"{tag}: variable mapping or objective differs across encodings")
    write_json(dst / "columns.json", names)
    weights = Counter(objective["dimacs_ids"])
    with (dst / "model.cnf").open() as cnf, (dst / "model.opb").open("w") as opb, (dst / "optimize.smt2").open("w") as smt:
        _, _, n, clauses = next(cnf).split()
        print(f"* #variable= {n} #constraint= {clauses}", file=opb)
        print("min:", *(f"+{v} x{k}" for k, v in weights.items()), ";", file=opb)
        print("(set-option :produce-models true)", file=smt)
        for i in range(1, count + 1):
            print(f"(declare-fun x{i} () Bool)", file=smt)
        for line in cnf:
            if line.startswith("c") or not line.strip():
                continue
            row = list(map(int, line.split()))
            if row[-1] != 0:
                raise ValueError(f"{tag}: noncanonical DIMACS")
            coeffs = Counter()
            for lit in row[:-1]:
                coeffs[abs(lit)] += 1 if lit > 0 else -1
            print(*(f"{v:+d} x{k}" for k, v in coeffs.items() if v),
                  f">= {1 - sum(lit < 0 for lit in row[:-1])} ;", file=opb)
            clause = " ".join(f"x{lit}" if lit > 0 else f"(not x{-lit})" for lit in row[:-1])
            print(f"(assert (or {clause}))", file=smt)
        terms = " ".join(f"(ite x{i} {weight} 0)" for i, weight in weights.items())
        print(f"(minimize (+ {terms}))\n(check-sat)", file=smt)
        print("(get-value (" + " ".join(f"x{i}" for i in range(1, count + 1)) + "))", file=smt)
    return {p.name: sha256_file(p) for p in sorted(dst.iterdir())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("root", "full_models", "earlier_models"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    source_manifest = existing_manifests()
    manifests = REPO / "benchmarks/paper-balanced-01"
    manifests.mkdir(exist_ok=True)
    cases = []
    engines = ["kissat", "open-wbo", "z3", "chuffed", "cp-sat", "scip", "roundingsat"]
    for tag in (*SOURCES, CONTROL):
        previous = source_manifest[tag]
        host, optimum, anchor, seconds = SOURCES.get(tag, (0, 4, None, None))
        folder = args.earlier_models if tag == "speck-07" else args.full_models
        hashes = materialize(args.root, folder / tag, tag)
        fields = {key: previous[key] for key in ("primitive", "primitive_family", "goal", "analysis", "parameters", "tier")}
        identifier = f"{CAMPAIGN}_{tag}"
        case = {**fields, "id": identifier, "source_case": tag, "host_slot": host,
                "reference_optimum": optimum, "hashes": hashes,
                "calibration": {"solver": anchor, "wall_seconds": seconds, "id": previous["id"]}}
        if tag == CONTROL:
            control = case
            continue
        cases.append(case)
        dims = "".join(f"{prefix}{fields['parameters'][name]}" for prefix, name in (
            ("r", "number_of_rounds"), ("b", "block_bit_size"), ("k", "key_bit_size"), ("s", "state_bit_size"),
        ) if name in fields["parameters"])
        stem = {"speck-07": "speck", "ascon-linear-02r": "ascon"}.get(tag, tag.split("-")[0])
        write_json(manifests / f"{stem}_{fields['analysis']}_find_optimal_{dims}_all_models.json", {
            **fields, "id": identifier, "campaign": CAMPAIGN, "calibration": case["calibration"],
            "reference_optimum": optimum, "input_sha256": hashes,
            "execution": {"runner": "container", "solver": "explicit", "kind": "staged_model",
                          "engines": engines, "source_case": tag, "num_threads": 1, "timeout_seconds": 300},
        })
    write_json(args.root / "plan.json", {
        "cases": cases, "control": control, "engines": engines, "campaign": CAMPAIGN,
        "claasp_revision": (REPO / "CLAASP_REVISION").read_text().strip(),
    })


if __name__ == "__main__":
    main()
