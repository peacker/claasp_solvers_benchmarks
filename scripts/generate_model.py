"""Generate and verify the frozen solver inputs for CLAASP benchmark cases."""

import argparse
from collections import Counter
from dataclasses import replace
from itertools import product
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from time import monotonic

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.claasp_bench.loader import load_benchmarks
from scripts.claasp_bench.results import sha256_file, write_json
from scripts.claasp_bench.upstream_solver_io import write_wcnf


TRAIL_EXPORT_CAMPAIGNS = {"linear_calibration", "trail_comparison_01"}
MODEL_FILES = ("model.lp", "model.cnf", "model.mzn", "model.smt2")


# Shared CLAASP trail models and their equivalent exports.

def build_relation(parameters, analysis="linear"):
    from claasp.primitives import Ascon, DES, Present, Simon, Speck
    from claasp.representations.constraints.smt.word_xor_linear import WordXorLinearSMTModel

    rounds = parameters["number_of_rounds"]
    variant = parameters["variant"]
    constructors = {
        "present-80": lambda: Present(key_bit_size=80, number_of_rounds=rounds),
        "simon-32-64": lambda: Simon(block_bit_size=32, key_bit_size=64, number_of_rounds=rounds),
        "speck-32-64": lambda: Speck(number_of_rounds=rounds),
        "des": lambda: DES(number_of_rounds=rounds, number_of_sboxes=8),
        "ascon": lambda: Ascon(number_of_rounds=rounds),
    }
    primitive = constructors[variant]()
    options = {"nonzero_input": "plaintext", "maximum_weight": parameters.get("weight_limit")}
    if analysis == "differential":
        from claasp.representations.constraints.smt.word_xor_differential import WordXorDifferentialSMTModel

        model = WordXorDifferentialSMTModel(
            primitive, fixed_input_differences=parameters["fixed_input_differences"], **options,
        )
    else:
        if "input_mask" in parameters:
            options.update(fixed_input_masks={"plaintext": int(parameters["input_mask"], 16)},
                           output_mask=int(parameters["output_mask"], 16))
        model = WordXorLinearSMTModel(primitive, fixed_inputs=parameters.get("fixed_inputs"), **options)
    return model, model.smt_formula()


def speck_suite_models(rounds, fixed_input_differences):
    from claasp.primitives import Speck
    from claasp.representations.constraints.milp.trails import WordXorDifferentialMILPModel
    from claasp.representations.constraints.sat.trails import WordXorDifferentialSATModel

    primitive = Speck(number_of_rounds=rounds)
    options = dict(nonzero_input="plaintext", fixed_input_differences=fixed_input_differences)
    cnf = WordXorDifferentialSATModel(primitive, **options).cnf_formula()
    lp = WordXorDifferentialMILPModel(primitive, **options).milp_model()
    return cnf, lp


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
    model, formula = build_relation(parameters, case.analysis)
    cnf = CNFFormula(formula.variables, formula.assertions, formula.provenance)
    lp = cnf_to_milp(cnf)
    cp = BooleanMiniZincLowerer().lower(cnf)
    verify_lowering(cnf, lp, cp)
    directory.mkdir(parents=True, exist_ok=False)
    weights = model._weight_names
    if case.goal == "minimize_trail_weight":
        if model._probability_bits or not weights:
            raise ValueError("expected Boolean bits for an exact integral objective")
        positions = {name: i for i, name in enumerate(cnf.variables, 1)}
        lp = replace(lp, objective=LinearExpression.from_terms(Counter(weights)))
        cp = replace(cp, solve="solve minimize sum([" +
                     ", ".join(f"bool2int(v_{name})" for name in weights) + "]);")
        (directory / "objective.json").write_text(json.dumps({
            "variables": weights, "dimacs_ids": [positions[name] for name in weights],
        }) + "\n")
    elif not (case.goal == "decide_weight_threshold" and isinstance(parameters["weight_limit"], int)):
        raise ValueError("expected an exact integer weight threshold")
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


# Single-format inputs and common-weight optimization inputs.

def cases_suffix(solver):
    return {"kissat": "cnf", "open-wbo": "wcnf"}[solver]


def generate_input(case, spec, solver, destination):
    if destination.exists():
        raise ValueError(f"output already exists: {destination}")
    with TemporaryDirectory() as tmp:
        cnf = destination if solver == "kissat" else Path(tmp) / "model.cnf"
        parameters = case.parameters
        if parameters.get("variant") == "keccak800":
            from claasp.primitives import Keccak
            from claasp.representations.constraints.sat.exporters import DimacsExporter
            from claasp.representations.constraints.sat.trails import WordXorLinearSATModel

            model = WordXorLinearSATModel(Keccak(parameters["number_of_rounds"], 32),
                                          nonzero_input="plaintext", maximum_weight=parameters["weight_limit"])
            text = DimacsExporter().export(model.cnf_formula(), include_variable_map=False)
            with cnf.open("x", encoding="ascii") as stream:
                stream.write(text)
        else:
            count, clauses, weights = boolean_relation(case, spec)
            with cnf.open("x") as stream:
                print("p cnf", count, len(clauses), file=stream)
                for clause in clauses:
                    print(*clause, 0, file=stream)
            if solver == "open-wbo":
                if not weights:
                    raise ValueError("MaxSAT route requires an exact integral Boolean objective")
                write_wcnf(cnf, weights, destination)
    digest = sha256_file(destination)
    expected = spec.get("input_sha256")
    if isinstance(expected, dict):
        expected = expected.get("model." + cases_suffix(solver))
    if expected and digest != expected:
        raise ValueError(f"{case.id}: generated solver input differs from the frozen hash")
    return digest


def boolean_relation(case, spec):
    parameters = case.parameters
    if spec.get("input_encoding") == "speck-suite-cnf":
        formula, lp = speck_suite_models(parameters["number_of_rounds"], parameters["fixed_input_differences"])
        objective = dict(lp.objective.terms)
        if not objective or set(objective.values()) != {1}:
            raise ValueError("SPECK suite requires a unit-weight objective")
        weights = [i for i, name in enumerate(formula.variables, 1) if name in objective]
        if len(weights) != len(objective):
            raise ValueError("SPECK objective variables are missing from the CNF")
        if "weight_limit" in parameters:
            count, extra = at_most(weights, parameters["weight_limit"], formula.variable_count)
            return count, (*formula.clauses, *extra), weights
        return formula.variable_count, formula.clauses, weights

    model, relation = build_relation(parameters, case.analysis)
    weights = []
    if not model._probability_bits and model._weight_names:
        positions = {name: i for i, name in enumerate(relation.variables, 1)}
        weights = [positions[name] for name in model._weight_names]
    return len(relation.variables), relation.assertions, weights


def generate_common_weight_inputs(data, case, dst):
    if case.primitive == "Speck-32/64":
        from claasp.representations.constraints.cp.lowering import BooleanMiniZincLowerer
        from claasp.representations.constraints.milp.exporter import LPExporter
        from claasp.representations.constraints.sat.exporters import DimacsExporter

        cnf, lp = speck_suite_models(case.parameters["number_of_rounds"], {"key": 0})
        cp = BooleanMiniZincLowerer().lower(cnf)
        verify_lowering(cnf, lp, cp)
        weights = dict(lp.objective.terms)
        if not weights or set(weights.values()) != {1}:
            raise ValueError("SPECK objective requires unit weights")
        cp = replace(cp, solve="solve minimize sum([" +
                     ", ".join(f"bool2int(v_{name})" for name in weights) + "]);")
        dst.mkdir(parents=True)
        (dst / "objective.json").write_text(json.dumps({
            "variables": list(weights),
            "dimacs_ids": [i for i, name in enumerate(cnf.variables, 1) if name in weights],
        }) + "\n")
        (dst / "model.lp").write_text(LPExporter().export(lp), encoding="ascii")
        (dst / "model.mzn").write_text(cp.source(), encoding="ascii")
        (dst / "model.cnf").write_text(DimacsExporter().export(cnf, include_variable_map=False), encoding="ascii")
    else:
        export_case(case, dst)
        (dst / "model.smt2").unlink()

    objective = json.loads((dst / "objective.json").read_text())
    mzn = (dst / "model.mzn").read_text()
    names = re.findall(r"(?m)^var bool: v_(\w+);$", mzn)
    count = write_wcnf(dst / "model.cnf", objective["dimacs_ids"], dst / "model.wcnf")
    cp_objective = re.findall(r"bool2int\(v_(\w+)\)", mzn.rsplit("solve minimize", 1)[-1])
    if (len(names) != count or len(set(names)) != count
            or Counter(names[i - 1] for i in objective["dimacs_ids"]) != Counter(objective["variables"])
            or Counter(cp_objective) != Counter(objective["variables"])):
        raise ValueError(f"{case.id}: variable mapping or objective differs across encodings")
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
                raise ValueError(f"{case.id}: noncanonical DIMACS")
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
    digests = {p.name: sha256_file(p) for p in dst.iterdir()}
    if digests != data["input_sha256"]:
        mismatch = sorted(name for name in digests.keys() | data["input_sha256"].keys()
                          if digests.get(name) != data["input_sha256"].get(name))
        raise ValueError(f"{case.id}: frozen input digests differ for {', '.join(mismatch)}")
    return digests


# Exact weight restrictions used by the current runner and archived replays.

def at_most(variables, threshold, count):
    """Encode exact prefix counts up to threshold+1 using Tseitin definitions."""
    if threshold < 0:
        return count, [()]
    if threshold >= len(variables):
        return count, []
    clauses = []
    past = [True] + [False] * (threshold + 1)

    def negate(lit):
        return not lit if type(lit) is bool else -lit

    def add(*lits):
        if not any(lit is True for lit in lits):
            clauses.append(tuple(lit for lit in lits if lit is not False))

    for index, var in enumerate(variables, 1):
        current = [True]
        for k in range(1, threshold + 2):
            if k > index:
                current.append(False)
                continue
            count += 1
            equal, keep, step = count, past[k], past[k-1]
            # equal <=> keep OR (var AND step)
            add(negate(keep), equal)
            add(-var, negate(step), equal)
            add(-equal, keep, var)
            add(-equal, keep, step)
            current.append(equal)
        past = current
    add(negate(past[threshold+1]))
    return count, clauses


def render_cnf_threshold(source, destination, limit, weights):
    with source.open() as original, destination.open("w") as target:
        _, _, variables, clauses = next(original).split()
        count, extra = at_most(list(weights.elements()), limit, int(variables))
        target.write(f"p cnf {count} {int(clauses)+len(extra)}\n")
        for line in original:
            target.write(line)
        for clause in extra:
            print(*clause, 0, file=target)


def render_native_threshold(source, target, limit):
    normal = source.read_text()
    if source.suffix == ".cnf":
        objective = json.loads(source.with_name("objective.json").read_text())
        header, clauses = normal.split("\n", 1)
        marker, kind, variables, rows = header.split()
        assert (marker, kind) == ("p", "cnf")
        count, extra = at_most(objective["dimacs_ids"], limit, int(variables))
        target.write_text(f"p cnf {count} {int(rows)+len(extra)}\n" + clauses
                          + "".join(" ".join(map(str, row)) + " 0\n" for row in extra))
    elif source.suffix == ".smt2":
        body, command = normal.rsplit("(check-sat)", 1)
        assert not command.strip()
        if "(define-fun benchmark_weight " not in body:
            names = json.loads(source.with_name("objective.json").read_text())["variables"]
            # QF_UF accepts Boolean clauses but the Z3 CLI rejects its
            # pseudo-Boolean extension under this logic. Reuse the exact
            # DIMACS counter and translate its clauses to ordinary SMT-LIB.
            count, clauses = at_most(range(1, len(names) + 1), limit, len(names))
            auxiliaries = [f"screen_count_{i}" for i in range(len(names)+1, count+1)]
            assert not any(name in body for name in auxiliaries)
            variables = names + auxiliaries
            definitions = "".join(f"(declare-const {name} Bool)\n" for name in auxiliaries)
            def term(lit):
                name = variables[abs(lit)-1]
                return name if lit > 0 else f"(not {name})"
            assertions = "".join(
                "(assert " + ("(or " + " ".join(map(term,row)) + ")" if row else "false") + ")\n"
                for row in clauses
            )
            target.write_text(body + definitions + assertions + "(check-sat)\n")
            return
        else:
            value = str(limit) if limit >= 0 else f"(- {-limit})"
            bound = f"(<= benchmark_weight {value})"
        target.write_text(f"{body}(assert {bound})\n(check-sat)\n")
    elif source.suffix == ".mzn":
        pattern = r"(?m)^solve minimize ([^;]+);$"
        def render_threshold(match):
            return f"constraint ({match[1]}) <= {limit};\nsolve satisfy;"
        result, edits = re.subn(pattern, render_threshold, normal)
        if edits != 1:
            raise ValueError("expected exactly one unannotated minimization item")
        target.write_text(result)
    else:
        raise ValueError("source must be DIMACS, SMT-LIB or MiniZinc")


def prepare_native_threshold(source, target, limit, render=render_native_threshold):
    target.mkdir(exist_ok=True)
    weights = json.loads((source / "objective.json").read_text())["variables"]
    lp = (source / "model.lp").read_text()
    _, constraints = lp.split("\nSubject To\n", 1)
    expression = " + ".join(weights)
    (target / "model.lp").write_text(
        f"Minimize\n objective: 0 {weights[0]}\nSubject To\n pilot_limit: "
        f"{expression} <= {limit}\n{constraints}"
    )
    for suffix in ("cnf", "mzn", "smt2"):
        render(source / f"model.{suffix}", target / f"model.{suffix}", limit)


# Archived native inputs that predate the shared CLAASP trail exports.

def put(path, content):
    path.write_text(content, encoding="ascii")


def activity_text(model):
    """Serialize the same integral expressions to MiniZinc and SMT-LIB."""
    def n(value):
        assert int(value) == value
        return str(int(value))

    def smt_int(value):
        return n(value) if value >= 0 else f"(- {n(-value)})"

    def cp_expr(expr):
        return " + ".join([f"({n(c)} * {v})" for v, c in expr.terms] + [n(expr.constant)])

    def smt_expr(expr):
        terms = [f"(* {smt_int(c)} {v})" for v, c in expr.terms] + [smt_int(expr.constant)]
        return f"(+ {' '.join(terms)})" if len(terms) > 1 else terms[0]

    mzn = []
    smt = ["(set-logic QF_LIA)"]
    for var in model.variables:
        assert var.kind.value != "continuous"
        lo, hi = var.lower_bound, var.upper_bound
        mzn.append(f"var {n(lo)}..{n(hi)}: {var.name};")
        smt.append(f"(declare-const {var.name} Int)")
        smt.append(f"(assert (<= {smt_int(lo)} {var.name} {smt_int(hi)}))")
    for row in model.constraints:
        op = row.sense.value
        mzn.append(f"constraint {cp_expr(row.expression)} {op} {n(row.rhs)};")
        smt.append(f"(assert ({op} {smt_expr(row.expression)} {smt_int(row.rhs)}))")
    mzn.append(f"solve minimize {cp_expr(model.objective)};")
    smt.extend([f"(define-fun benchmark_weight () Int {smt_expr(model.objective)})", "(check-sat)"])
    return "\n".join(mzn) + "\n", "\n".join(smt) + "\n"


def activity_cnf(model, directory):
    """Emit exact clauses by excluding each violating local Boolean assignment."""
    assert all(v.kind.value == "binary" for v in model.variables)
    ids = {v.name: i for i, v in enumerate(model.variables, 1)}
    clauses = []
    for row in model.constraints:
        terms = row.expression.terms
        rhs = row.rhs - row.expression.constant
        sense = row.sense.value
        if len(terms) > 10:
            assert sense == ">=" and rhs == 1 and all(c == 1 for _, c in terms)
            clauses.append(tuple(ids[name] for name, _ in terms))
            continue
        for assignment in product((0, 1), repeat=len(terms)):
            lhs = sum(c * bit for (_, c), bit in zip(terms, assignment, strict=True))
            feasible = {"=": lhs == rhs, ">=": lhs >= rhs, "<=": lhs <= rhs}[sense]
            if not feasible:
                clauses.append(tuple((-1 if bit else 1) * ids[name]
                                     for (name, _), bit in zip(terms, assignment, strict=True)))
    assert all(c == 1 for _, c in model.objective.terms) and model.objective.constant == 0
    weights = [name for name, _ in model.objective.terms]
    put(directory / "objective.json", json.dumps({"variables": weights,
                                                "dimacs_ids": [ids[v] for v in weights]}) + "\n")
    put(directory / "model.cnf", f"p cnf {len(ids)} {len(clauses)}\n"
        + "".join(" ".join(map(str, clause)) + " 0\n" for clause in clauses))


def generate_native_inputs(case, directory):
    if case.parameters.get("variant"):
        export_case(case, directory)
        return

    from claasp.analysis.wordwise_activity import WordwiseActivityAnalysis
    from claasp.primitives import Craft, Keccak, Midori, Speck
    from claasp.representations.constraints.cp.trails import WordXorDifferentialCPModel, WordXorLinearCPModel
    from claasp.representations.constraints.milp.exporter import LPExporter
    from claasp.representations.constraints.milp.lowering import cnf_to_milp
    from claasp.representations.constraints.milp.trails import WordXorDifferentialMILPModel
    from claasp.representations.constraints.sat.exporters import DimacsExporter
    from claasp.representations.constraints.sat.trails import WordXorDifferentialSATModel, WordXorLinearSATModel
    from claasp.representations.constraints.smt.exporter import SMTLibExporter
    from claasp.representations.constraints.smt.word_xor_differential import WordXorDifferentialSMTModel
    from claasp.representations.constraints.smt.word_xor_linear import WordXorLinearSMTModel

    rounds = case.parameters["number_of_rounds"]
    if case.primitive in {"CRAFT", "Midori", "Midori-64", "MIDORI"}:
        primitive = Craft(rounds) if case.primitive == "CRAFT" else Midori(number_of_rounds=rounds)
        zero = tuple(name for name in primitive.graph.input_arrays if name != "plaintext")
        model = WordwiseActivityAnalysis(primitive).model(active_input="plaintext", zero_difference_inputs=zero).milp_model()
        directory.mkdir(parents=True)
        put(directory / "model.lp", LPExporter().export(model))
        activity_cnf(model, directory)
        mzn, smt = activity_text(model)
        put(directory / "model.mzn", mzn)
        put(directory / "model.smt2", smt)
        return

    family = "speck" if case.primitive == "Speck-32/64" else "keccak"
    directory.mkdir(parents=True)
    if family == "speck":
        primitive = Speck(number_of_rounds=rounds)
        options = dict(nonzero_input="plaintext", fixed_input_differences={"key": 0})
        sat_class, smt_class, cp_class = WordXorDifferentialSATModel, WordXorDifferentialSMTModel, WordXorDifferentialCPModel
    elif case.primitive == "Keccak-800":
        primitive = Keccak(rounds, 32)
        options = dict(nonzero_input="plaintext", maximum_weight=case.parameters["weight_limit"])
        sat_class, smt_class, cp_class = WordXorLinearSATModel, WordXorLinearSMTModel, WordXorLinearCPModel
    else:
        raise ValueError(f"No archived native exporter for {case.primitive}")
    smt = smt_class(primitive, **options).smt_formula()
    cnf = sat_class(primitive, **options).cnf_formula()
    cp = cp_class(primitive, **options).cp_model()
    milp = WordXorDifferentialMILPModel(primitive, **options).milp_model() if family == "speck" else cnf_to_milp(cnf)
    if smt.variables != cnf.variables or smt.assertions != cnf.clauses:
        raise ValueError("frozen SAT and SMT encodings differ")
    verify_lowering(cnf, milp, cp)
    if family == "speck":
        weights = dict(milp.objective.terms)
        assert weights and set(weights.values()) == {1}
        ids = [i for i, v in enumerate(cnf.variables, 1) if v in weights]
        put(directory / "objective.json", json.dumps({"variables": list(weights), "dimacs_ids": ids}) + "\n")
        cp = replace(cp, solve="solve minimize sum([" +
                     ", ".join(f"bool2int(v_{name})" for name in weights) + "]);")
    put(directory / "model.lp", LPExporter().export(milp))
    put(directory / "model.cnf", DimacsExporter().export(cnf, include_variable_map=False))
    put(directory / "model.smt2", SMTLibExporter().export(smt, include_values=False))
    put(directory / "model.mzn", cp.source())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--claasp-revision", required=True)
    parser.add_argument("--kissat", help="optional Kissat path for a short, unscored CNF witness smoke check")
    parser.add_argument("--smoke-seconds", type=int, default=3)
    args = parser.parse_args()
    cases = sorted(load_benchmarks(args.manifests), key=lambda case: case.id)
    if not cases or any(case.campaign not in TRAIL_EXPORT_CAMPAIGNS for case in cases):
        parser.error("expected trail benchmark manifests")
    checksums, report, exported = [], [], {}
    for case in cases:
        source_case = case.execution.task["source_case"]
        signature = (case.analysis, case.goal, case.parameters)
        if source_case in exported:
            if exported[source_case] != signature:
                raise ValueError(f"mixed models for source {source_case}")
            continue
        exported[source_case] = signature
        directory = args.output / "claasp" / source_case
        model, formula, row = export_case(case, directory)
        if args.kissat:
            from scripts.verify_trail import check_with_kissat

            row["witness_smoke"] = check_with_kissat(
                directory, args.kissat, args.smoke_seconds, model, formula,
                case.parameters.get("weight_limit"), case.analysis,
            )
            expected = case.execution.expected_status
            smoke_status = row["witness_smoke"]["status"]
            if expected in {"sat", "unsat"} and smoke_status not in {expected, expected + "_reported", "timeout"}:
                raise ValueError(f"Kissat smoke contradicts the expected result for {case.id}")
        report.append(row)
        for path in sorted(directory.iterdir()):
            checksums.append(f"{sha256_file(path)}  {path.relative_to(args.output)}")
        print(json.dumps(row), flush=True)
    (args.output / "MODEL-SHA256SUMS").write_text("\n".join(checksums) + "\n")
    (args.output / "verification.json").write_text(json.dumps({
        "claasp_revision": args.claasp_revision, "cases": report,
    }, indent=2) + "\n")


if __name__ == "__main__":
    main()
