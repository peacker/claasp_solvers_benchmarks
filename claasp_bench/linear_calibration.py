"""Export and check the exact CLAASP v5 relations used by linear calibration."""

from __future__ import annotations

import argparse
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import json
from math import log2
from pathlib import Path
import re
import subprocess
from time import monotonic

from .loader import load_benchmarks


CAMPAIGN = "linear_calibration"
MODEL_FILES = ("model.lp", "model.cnf", "model.mzn", "model.smt2")


def build_relation(parameters):
    from claasp.primitives import Ascon, DES, Present, Simon
    from claasp.representations.constraints.smt.word_xor_linear import WordXorLinearSMTModel

    rounds = parameters["number_of_rounds"]
    variant = parameters["variant"]
    constructors = {
        "present-80": lambda: Present(key_bit_size=80, number_of_rounds=rounds),
        "simon-32-64": lambda: Simon(block_bit_size=32, key_bit_size=64, number_of_rounds=rounds),
        "des": lambda: DES(number_of_rounds=rounds, number_of_sboxes=8),
        "ascon": lambda: Ascon(number_of_rounds=rounds),
    }
    model = WordXorLinearSMTModel(
        constructors[variant](), nonzero_input="plaintext",
        fixed_inputs=parameters.get("fixed_inputs"), maximum_weight=parameters.get("weight_limit"),
    )
    return model, model.smt_formula()


def check_assignment(model, assignment, objective, limit):
    trail = model.decode_characteristic(assignment)
    if not model.check_characteristic(trail):
        raise ValueError("assignment failed independent CLAASP component and wiring checks")
    correlation = Fraction(trail.sign)
    for step in trail.steps:
        transition = step.transition
        correlation *= abs(Fraction(transition.numerator, transition.denominator))
    magnitude = abs(correlation)
    if limit is None:
        if magnitude != Fraction(1, 1 << objective):
            raise ValueError("model objective differs from the exact trail correlation")
        weight = objective
    else:
        if magnitude < Fraction(1, 1 << limit):
            raise ValueError("exact trail correlation violates the weight bound")
        weight = log2(magnitude.denominator) - log2(magnitude.numerator)
    return {
        "objective": weight, "signed_correlation": str(correlation),
        "input_masks": {name: hex(mask) for name, mask in trail.input_masks},
        "output_mask": hex(trail.output_mask),
    }


def verify_trial(parameters, folder, engine, witness):
    model, formula = build_relation(parameters)
    paths = (folder / "checked.sol", folder / engine / "result.sol")
    path = next((path for path in paths if path.is_file()), None)
    if path is None:
        raise ValueError("missing solution for independent CLAASP replay")
    entries = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            name, value = line.split()
            entries[name] = round(Fraction(value))
    assignment = {name: entries.get(name, 0) for name in formula.variables}
    semantic = check_assignment(model, assignment, witness["objective"], parameters.get("weight_limit"))
    return {**witness, **semantic}


def verify_lowering(cnf, lp, cp):
    if tuple(variable.name for variable in lp.variables) != cnf.variables:
        raise ValueError("DIMACS and LP variable order differs")
    if cp.declarations != tuple(f"var bool: v_{name};" for name in cnf.variables):
        raise ValueError("MiniZinc variable order differs")
    for clause, row, cp_row in zip(cnf.clauses, lp.constraints, cp.constraints, strict=True):
        coefficients, negative, literals = {}, 0, []
        for literal in clause:
            name = cnf.variables[abs(literal) - 1]
            coefficients[name] = coefficients.get(name, 0) + (1 if literal > 0 else -1)
            negative += literal < 0
            literals.append(f"v_{name}" if literal > 0 else f"not v_{name}")
        if (dict(row.expression.terms) != {name: c for name, c in coefficients.items() if c}
                or row.sense.value != ">=" or row.rhs != 1 - negative
                or cp_row != "constraint " + r" \/ ".join(literals) + ";"):
            raise ValueError("LP or MiniZinc row differs from its source clause")


def export_case(case, directory):
    from claasp.representations.constraints.cp.lowering import BooleanMiniZincLowerer
    from claasp.representations.constraints.milp.exporter import LPExporter
    from claasp.representations.constraints.milp.lowering import cnf_to_milp
    from claasp.representations.constraints.milp.model import LinearExpression
    from claasp.representations.constraints.sat import CNFFormula
    from claasp.representations.constraints.sat.exporters import DimacsExporter
    from claasp.representations.constraints.smt.exporter import SMTLibExporter

    started = monotonic()
    parameters = case.parameters
    model, formula = build_relation(parameters)
    cnf = CNFFormula(formula.variables, formula.assertions, formula.provenance)
    lp = cnf_to_milp(cnf)
    cp = BooleanMiniZincLowerer().lower(cnf)
    verify_lowering(cnf, lp, cp)
    directory.mkdir(parents=True, exist_ok=False)
    weights = model._weight_names
    if case.goal == "minimize_trail_weight":
        if model._probability_bits or not weights or len(weights) != len(set(weights)):
            raise ValueError("expected distinct unary bits for an exact integral objective")
        positions = {name: i for i, name in enumerate(cnf.variables, 1)}
        lp = replace(lp, objective=LinearExpression.from_terms(dict.fromkeys(weights, 1)))
        cp = replace(cp, solve="solve minimize sum([" +
                     ", ".join(f"bool2int(v_{name})" for name in weights) + "]);")
        (directory / "objective.json").write_text(json.dumps({
            "variables": weights, "dimacs_ids": [positions[name] for name in weights],
        }) + "\n")
    elif not (case.goal == "decide_weight_threshold" and isinstance(parameters["weight_limit"], int)
              and model._probability_bits):
        raise ValueError("expected an exact rational-product threshold")
    exports = (
        LPExporter().export(lp),
        DimacsExporter().export(cnf, include_variable_map=False),
        cp.source(),
        SMTLibExporter().export(formula, include_values=False),
    )
    for name, data in zip(MODEL_FILES, exports, strict=True):
        (directory / name).write_text(data, encoding="ascii")
    return model, formula, {
        "case": case.id, "variables": len(cnf.variables), "clauses": len(cnf.clauses),
        "objective_bits": len(weights), "product_bits": len(model._probability_bits),
        "model_build_seconds": monotonic() - started,
    }


def check_with_kissat(directory, executable, seconds, model, formula, limit):
    cnf = directory / "model.cnf"
    try:
        run = subprocess.run([executable, str(cnf)], capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    if run.returncode == 20:
        return {"status": "unsat_reported"}
    if run.returncode != 10:
        raise ValueError(f"local CNF smoke check failed: {run.stderr}")
    literals = [int(value) for line in re.findall(r"(?m)^v (.*)$", run.stdout)
                for value in line.split() if value != "0"]
    assignment = {formula.variables[abs(literal) - 1]: int(literal > 0) for literal in literals}
    objective = sum(assignment[name] for name in model._weight_names)
    return {"status": "sat", **check_assignment(model, assignment, objective, limit)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--claasp-revision", required=True)
    parser.add_argument("--kissat", help="optional Kissat path for a short, unscored CNF witness smoke check")
    parser.add_argument("--smoke-seconds", type=int, default=3)
    args = parser.parse_args()
    cases = sorted(load_benchmarks(args.manifests), key=lambda case: case.id)
    if not cases or any(case.campaign != CAMPAIGN for case in cases):
        parser.error("expected linear-calibration manifests")
    checksums, report = [], []
    for case in cases:
        directory = args.output / "claasp" / case.execution.task["source_case"]
        model, formula, row = export_case(case, directory)
        if args.kissat:
            row["witness_smoke"] = check_with_kissat(
                directory, args.kissat, args.smoke_seconds, model, formula,
                case.parameters.get("weight_limit"),
            )
        report.append(row)
        for path in sorted(directory.iterdir()):
            checksums.append(f"{sha256(path.read_bytes()).hexdigest()}  {path.relative_to(args.output)}")
        print(json.dumps(row), flush=True)
    (args.output / "MODEL-SHA256SUMS").write_text("\n".join(checksums) + "\n")
    (args.output / "verification.json").write_text(json.dumps({
        "claasp_revision": args.claasp_revision, "cases": report,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
