import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.claasp_bench.upstream_solver_io import read_maxsat_answer, write_wcnf


class MaxsatEncodingTests(unittest.TestCase):
    def test_staged_constraints_stay_hard_and_objective_has_unit_costs(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "fixture.cnf"
            problem = Path(directory) / "fixture.wcnf"
            source.write_text("c fixture\np cnf 3 2\n1 0\n2 3 0\n")
            self.assertEqual(write_wcnf(source, [1, 2, 3], problem), 3)
            self.assertEqual(
                problem.read_text(),
                "p wcnf 3 5 4\n4 1 0\n4 2 3 0\n1 -1 0\n1 -2 0\n1 -3 0\n",
            )

    def test_read_competition_and_signed_literal_output(self):
        for output in ("o 3\no 2\ns OPTIMUM FOUND\nv 101\n", "o 2\ns OPTIMUM FOUND\nv 1 -2\nv 3 0\n"):
            status, objective, witness = read_maxsat_answer(output, 3, returncode=30)
            self.assertEqual((status, objective, tuple(witness)), ("optimal", 2, (1, -2, 3)))
        with self.assertRaises(ValueError):
            read_maxsat_answer("o 2\ns OPTIMUM FOUND\n", 3, returncode=30)

    def test_old_claasp_pin_can_still_decode_historical_answers(self):
        with patch("scripts.claasp_bench.upstream_solver_io._claasp_attribute", return_value=None):
            self.assertEqual(read_maxsat_answer("o 1\ns OPTIMUM FOUND\nv 1\n", 1), ("optimal", 1, [1]))
