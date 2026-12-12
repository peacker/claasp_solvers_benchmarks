"""Check projected equivalence with small, deterministic solver responses."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
import unittest
from unittest.mock import patch

from scripts.claasp_bench import equivalence


class EquivalenceTests(unittest.TestCase):
    def compare(self, responses, limit=1):
        backends = {"z3": equivalence.backend_for("z3"), "gecode": equivalence.minizinc_backend("gecode")}
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "model.smt2").write_text("(check-sat)\n")
            (root / "model.mzn").write_text("solve satisfy;\n")
            queries = []

            def query(command, directory, seconds):
                queries.append(Path(command[-1]).read_text())
                stdout = next(responses)
                return (None if stdout is None else 0), stdout or "", "", 0.01

            with patch.object(equivalence, "run_query", side_effect=query):
                result = equivalence.check_equivalence(
                    backends, root, root / "runs", ("trail", "helper"), ("trail",),
                    lambda assignment: assignment["trail"], monotonic() + 2, limit,
                )
            return result, queries

    def test_auxiliary_bits_may_differ_and_exhaustion_checks_the_exact_limit(self):
        result, queries = self.compare(iter([
            "sat\n(define-fun trail () Bool true)\n(define-fun helper () Bool false)\n", "unsat\n",
            '{"type":"solution","output":{"json":{"v_trail":true,"v_helper":true}}}\n',
            '{"type":"status","status":"UNSATISFIABLE"}\n',
        ]))
        self.assertTrue(result["same_trails"])
        self.assertTrue(result["complete"])
        self.assertEqual(queries[1], "\n(assert (or (not trail)))\n(check-sat)\n")
        self.assertEqual(queries[3], "\nconstraint not v_trail;\nsolve satisfy;\n")

    def test_distinguishes_exhausted_disagreement_from_timeout(self):
        sat = "sat\n(define-fun trail () Bool true)\n(define-fun helper () Bool false)\n"
        for answer, expected in [
            ('{"type":"status","status":"UNSATISFIABLE"}\n', False),
            (None, None),
        ]:
            with self.subTest(answer=answer):
                result, _ = self.compare(iter([sat, "unsat\n", answer]))
                self.assertIs(result["same_trails"], expected)

    def test_rejects_a_duplicate_projected_solution(self):
        sat = "sat\n(define-fun trail () Bool true)\n(define-fun helper () Bool false)\n"
        with self.assertRaisesRegex(ValueError, "duplicate projected assignment"):
            self.compare(iter([sat, sat]))

    def test_limit_with_another_solution_is_inconclusive(self):
        sat_true = "sat\n(define-fun trail () Bool true)\n(define-fun helper () Bool false)\n"
        sat_false = sat_true.replace("trail () Bool true", "trail () Bool false")
        result, _ = self.compare(iter([
            sat_true, sat_false, '{"type":"status","status":"UNSATISFIABLE"}\n',
        ]))
        self.assertEqual(result["solvers"]["z3"]["status"], "trail_limit")
        self.assertIsNone(result["same_trails"])
