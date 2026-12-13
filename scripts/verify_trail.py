"""Check decoded trails against CLAASP's component and wiring semantics."""

from fractions import Fraction
from math import log2
import subprocess

from scripts.claasp_bench.upstream_solver_io import kissat_command, read_kissat_answer
from scripts.generate_model import build_relation


def check_assignment(model, assignment, objective, limit, analysis="linear"):
    trail = model.decode_characteristic(assignment)
    if not model.check_characteristic(trail):
        raise ValueError("assignment failed independent CLAASP component and wiring checks")
    coefficient = Fraction(trail.sign if analysis == "linear" else 1)
    for step in trail.steps:
        transition = step.transition
        coefficient *= abs(Fraction(transition.numerator, transition.denominator))
    magnitude = abs(coefficient)
    if limit is None:
        if magnitude != Fraction(1, 1 << objective):
            raise ValueError("model objective differs from the exact trail coefficient")
        weight = objective
    else:
        if magnitude < Fraction(1, 1 << limit):
            raise ValueError("exact trail coefficient violates the weight bound")
        weight = log2(magnitude.denominator) - log2(magnitude.numerator)
    if analysis == "differential":
        return {"objective": weight, "probability": str(coefficient),
                "input_differences": {name: hex(value) for name, value in trail.input_differences},
                "output_difference": hex(trail.output_difference)}
    return {
        "objective": weight, "signed_correlation": str(coefficient),
        "input_masks": {name: hex(mask) for name, mask in trail.input_masks},
        "output_mask": hex(trail.output_mask),
    }


def verify_trial(parameters, folder, engine, witness, analysis="linear"):
    model, formula = build_relation(parameters, analysis)
    paths = (folder / "best-verified.sol", folder / "checked.sol", folder / engine / "result.sol")
    path = next((path for path in paths if path.is_file()), None)
    if path is None:
        raise ValueError("missing solution for independent CLAASP replay")
    entries = {}
    for line in path.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            name, value = line.split()
            entries[name] = round(Fraction(value))
    assignment = {name: entries.get(name, 0) for name in formula.variables}
    semantic = check_assignment(model, assignment, witness["objective"], parameters.get("weight_limit"), analysis)
    return {**witness, **semantic}


def check_with_kissat(directory, executable, seconds, model, formula, limit, analysis="linear"):
    cnf = directory / "model.cnf"
    try:
        run = subprocess.run(kissat_command(executable, cnf), capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return {"status": "timeout"}
    status, literals = read_kissat_answer(run.stdout, run.returncode)
    if status == "unsat":
        return {"status": "unsat_reported"}
    assignment = {formula.variables[abs(literal) - 1]: int(literal > 0) for literal in literals}
    objective = sum(assignment[name] for name in model._weight_names)
    return {"status": "sat", **check_assignment(model, assignment, objective, limit, analysis)}
