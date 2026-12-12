"""Regenerate the exact v5 base inputs for native archive replays."""

from dataclasses import replace
from itertools import product
import json
import re

from .linear_calibration import export_case, verify_lowering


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


def generate(case, directory):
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


def render(source, target, limit):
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
