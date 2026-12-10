#!/usr/bin/env python3
"""Generate the fixed confirmation cohort and establish threshold references."""

import argparse
from math import ceil
from pathlib import Path
import shutil
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from claasp_bench.linear_calibration import build_relation, check_assignment
from claasp_bench.maxsat import write_wcnf
from claasp_bench.option_screen import sha256_file, write_json

CAMPAIGN = "solver_options_confirmation"
CASES = {
    "present-80": ("PRESENT", "bit_based_SPN", {"block_bit_size": 64, "key_bit_size": 80}, 6, 14),
    "simon-32-64": ("SIMON-32/64", "Feistel", {"block_bit_size": 32, "key_bit_size": 64}, 9, 14),
    "ascon": ("Ascon", "permutation", {"state_bit_size": 320}, 2, 5),
}
CONFIGS = {
    "kissat": ["default", "sat", "unsat"],
    "open-wbo": ["default", "no-lcm", "no-random-branching-no-lcm"],
}


def parameters(variant, rounds, analysis):
    _, _, sizes, _, _ = CASES[variant]
    fields = {"variant": variant, "number_of_rounds": rounds, **sizes,
              "endpoints": "free", "input_condition": "nonzero",
              "construction": "Feistel" if variant == "simon-32-64" else "SPN",
              "nonlinear_operations": ["and"] if variant == "simon-32-64" else ["sbox"]}
    if analysis == "linear":
        fields["weight_definition"] = "negative_log2_absolute_correlation"
        if "key_bit_size" in sizes:
            fields["fixed_inputs"] = {"key": 0}
    else:
        fields.update(weight_definition="negative_log2_probability", fixed_input_differences={"key": 0})
    return fields


def write_cnf(path, variables, clauses):
    with path.open("w") as stream:
        print("p cnf", len(variables), len(clauses), file=stream)
        for clause in clauses:
            print(*clause, 0, file=stream)


def run_kissat(formula, target, blocked=()):
    write_cnf(target, formula.variables, (*formula.assertions, *blocked))
    result = subprocess.run(["kissat", "--seed=1", str(target)], capture_output=True,
                            text=True, timeout=45)
    if result.returncode == 20:
        return None
    if result.returncode != 10:
        raise RuntimeError(result.stderr)
    assignment = {}
    for line in result.stdout.splitlines():
        if line.startswith("v "):
            for bit in map(int, line[2:].split()):
                if bit:
                    assignment[formula.variables[abs(bit) - 1]] = int(bit > 0)
    return assignment


def reference_pairs(root):
    from claasp.representations.constraints.smt.exporter import SMTLibExporter

    source = root / "reference"
    source.mkdir()
    for variant, (_, _, _, rounds, ceiling) in CASES.items():
        fields = parameters(variant, rounds, "linear")
        model, formula = build_relation({**fields, "weight_limit": ceiling})
        positions = {name: i for i, name in enumerate(formula.variables, 1)}
        endpoints = (*model._unit_arrays["plaintext"], *model._output)
        blocked = []
        for sample in (1, 2):
            label = f"{variant}-linear-{rounds:02d}r-fixed-s{sample}"
            scratch = source / f"{label}-derivation.cnf"
            assignment = run_kissat(formula, scratch, blocked)
            if assignment is None:
                raise ValueError(f"no seed trail for {label}")
            witness = check_assignment(model, assignment, None, ceiling)
            blocked.append(tuple((-1 if assignment[name] else 1) * positions[name] for name in endpoints))
            fixed = {**fields, "endpoints": "fixed",
                     "input_mask": witness["input_masks"]["plaintext"], "output_mask": witness["output_mask"]}
            lo, hi = 0, ceil(witness["objective"])
            while lo < hi:
                middle = (lo + hi) // 2
                _, probe = build_relation({**fixed, "weight_limit": middle})
                if run_kissat(probe, scratch) is None:
                    lo = middle + 1
                else:
                    hi = middle
            if lo == 0:
                raise ValueError(f"expected a positive fixed-endpoint minimum for {label}")
            sat_model, sat_formula = build_relation({**fixed, "weight_limit": lo})
            sat = run_kissat(sat_formula, scratch)
            if sat is None:
                raise ValueError(f"minimum bound lacks a witness for {label}")
            verified = check_assignment(sat_model, sat, None, lo)
            _, unsat_formula = build_relation({**fixed, "weight_limit": lo - 1})
            smt = source / f"{label}-lower.smt2"
            smt.write_text(SMTLibExporter().export(unsat_formula, include_values=False))
            reference = subprocess.run(["z3", str(smt)], capture_output=True, text=True,
                                       check=True, timeout=60)
            if reference.stdout.strip() != "unsat":
                raise ValueError(f"Z3 did not establish the lower threshold for {label}")
            proof = {"minimum_integer_threshold": lo, "witness": verified, "lower_reference": "Z3 unsat",
                     "lower_smt2_sha256": sha256_file(smt)}
            write_json(source / f"{label}.json", proof)
            print(label, lo, flush=True)
            yield label, fixed, lo, sat_formula, unsat_formula, proof


def manifest(case, solver):
    return {
        **{key: case[key] for key in ("primitive", "primitive_family", "goal", "analysis", "parameters", "tier")},
        "id": case["manifest_id"], "campaign": CAMPAIGN,
        "input_sha256": case["sha256"],
        "execution": {"runner": "container", "solver": solver, "kind": "staged_model",
                      "source_case": case["id"], "num_threads": 1, "timeout_seconds": 300,
                      "expected_status": case["expected_status"]},
    }


def manifest_name(case, solver):
    fields = case["parameters"]
    primitive = fields["variant"].split("-")[0]
    task = "decide_threshold" if solver == "kissat" else "find_optimal"
    dimensions = "".join(f"{prefix}{fields[key]}" for prefix, key in (
        ("r", "number_of_rounds"), ("b", "block_bit_size"), ("k", "key_bit_size"),
        ("s", "state_bit_size"), ("w", "weight_limit"),
    ) if key in fields)
    suffix = "_" + case["id"].split("-fixed-")[-1].split("-")[0] if fields["endpoints"] == "fixed" else ""
    return f"{primitive}_{case['analysis']}_{task}_{dimensions}_sat{suffix}.json"


def add_case(solver, label, fields, analysis, expected, model_path, **extra):
    if fields["variant"] == "speck-32-64":
        primitive, family = "Speck-32/64", "ARX"
    else:
        primitive, family, *_ = CASES[fields["variant"]]
    return {"id": label, "manifest_id": f"{CAMPAIGN}_{label}", "primitive": primitive,
            "primitive_family": family, "analysis": analysis, "parameters": fields, "tier": "extended",
            "goal": "decide_weight_threshold" if solver == "kissat" else "minimize_trail_weight",
            "expected_status": expected, "sha256": sha256_file(model_path), **extra}


def optimization_case(root, label, fields, analysis):
    from claasp.primitives import Speck
    from claasp.representations.constraints.smt.word_xor_differential import WordXorDifferentialSMTModel

    if fields["variant"] == "speck-32-64":
        primitive = Speck(number_of_rounds=fields["number_of_rounds"])
        model = WordXorDifferentialSMTModel(primitive, nonzero_input="plaintext", fixed_input_differences={"key": 0})
        formula = model.smt_formula()
    else:
        model, formula = build_relation(fields, analysis)
    if model._probability_bits or not model._weight_names:
        raise ValueError(f"{label} lacks an exact integral weight objective")
    positions = {name: i for i, name in enumerate(formula.variables, 1)}
    bits = [positions[name] for name in model._weight_names]
    cnf = root / "reference" / f"{label}.cnf"
    write_cnf(cnf, formula.variables, formula.assertions)
    wcnf = root / "open-wbo" / "models" / f"{label}.wcnf"
    write_wcnf(cnf, bits, wcnf)
    witness = run_kissat(formula, cnf)
    if witness is None:
        raise ValueError(f"{label} has no smoke witness")
    cost = sum(witness[formula.variables[index - 1]] for index in bits)
    verified = check_assignment(model, witness, cost, None, analysis)
    print(label, "witness weight", cost, flush=True)
    return add_case("open-wbo", label, fields, analysis, None, wcnf,
                    source_cnf_sha256=sha256_file(cnf), smoke_witness=verified)


def prepare(root, manifests, screen_binaries, timer):
    case_sets = {solver: [] for solver in CONFIGS}
    for solver in CONFIGS:
        (root / solver / "models").mkdir(parents=True)
        bin_dir = root / solver / "bin"
        bin_dir.mkdir()
        shutil.copy2(screen_binaries / solver / "bin" / solver, bin_dir / solver)
        shutil.copy2(timer, bin_dir / "gnu-time")
        shutil.copytree(REPO / "claasp_bench", root / solver / "claasp_bench",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(REPO / "scripts/run-option-screen.sh", root / solver)
    for label, fields, limit, sat, unsat, proof in reference_pairs(root):
        for threshold, formula, expected in ((limit - 1, unsat, "unsat"), (limit, sat, "sat")):
            case_id = f"{label}-w{threshold:02d}"
            path = root / "kissat" / "models" / f"{case_id}.cnf"
            write_cnf(path, formula.variables, formula.assertions)
            case_sets["kissat"].append(add_case(
                "kissat", case_id, {**fields, "weight_limit": threshold}, "linear", expected, path,
                reference=proof,
            ))
        if fields["variant"] == "ascon":
            case_sets["open-wbo"].append(optimization_case(root, label, fields, "linear"))
    for variant, rounds in (("present-80", (6, 8)), ("simon-32-64", (9, 11))):
        for round_count in rounds:
            for analysis in ("linear", "differential"):
                label = f"{variant}-{analysis}-{round_count:02d}r"
                fields = parameters(variant, round_count, analysis)
                case_sets["open-wbo"].append(optimization_case(root, label, fields, analysis))
    for rounds in (10, 11):
        fields = {"variant": "speck-32-64", "number_of_rounds": rounds, "block_bit_size": 32,
                  "key_bit_size": 64, "endpoints": "free", "input_condition": "nonzero",
                  "construction": "ARX_round_function", "nonlinear_operations": ["modular_addition"],
                  "weight_definition": "negative_log2_probability", "fixed_input_differences": {"key": 0}}
        case_sets["open-wbo"].append(optimization_case(root, f"speck-{rounds:02d}", fields, "differential"))
    manifests.mkdir(parents=True, exist_ok=True)
    for solver, cases in case_sets.items():
        if len(cases) != 12:
            raise ValueError("expected twelve held-out cases per solver")
        plan = {"solver": solver, "campaign": CAMPAIGN, "configurations": CONFIGS[solver], "cases": cases,
                "claasp_revision": (REPO / "CLAASP_REVISION").read_text().strip(),
                "binary_sha256": sha256_file(root / solver / "bin" / solver),
                "reference_kissat_version": subprocess.check_output(["kissat", "--version"], text=True).strip(),
                "reference_z3_version": subprocess.check_output(["z3", "--version"], text=True).strip()}
        write_json(root / solver / "plan.json", plan)
        for case in cases:
            write_json(manifests / manifest_name(case, solver), manifest(case, solver))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("root", "manifests", "screen_binaries", "timer"):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    prepare(args.root, args.manifests, args.screen_binaries, args.timer)
