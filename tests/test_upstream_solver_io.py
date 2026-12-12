"""The runner uses the public solver I/O once the pinned CLAASP provides it."""

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.claasp_bench import upstream_solver_io


class UpstreamSolverIOTests(unittest.TestCase):
    def test_kissat_delegates_command_and_answer_without_resolving_a_replay_path(self):
        binary, source = Path("bin/kissat"), Path("model.cnf")
        command = ["bin/kissat", "--seed=33", "--sat", "model.cnf"]
        driver = Mock()
        driver.return_value.command.return_value = command
        driver.parse_dimacs_result.return_value = SimpleNamespace(value="satisfiable"), (1,)
        with patch.object(upstream_solver_io, "_claasp_attribute", return_value=driver):
            self.assertEqual(upstream_solver_io.kissat_command(binary, source, seed=33, options=("--sat",)), command)
            self.assertEqual(upstream_solver_io.read_kissat_answer("fixture", 10), ("sat", (1,)))
        driver.assert_called_once_with("bin/kissat")
        driver.return_value.command.assert_called_once_with(source, seed=33, options=("--sat",))
        driver.parse_dimacs_result.assert_called_once_with("fixture", returncode=10)

    def test_maxsat_delegates_weighted_io_and_preserves_partial_answers(self):
        source = Path("model.wcnf")
        write, cost, driver = Mock(return_value=3), Mock(return_value=2), Mock()
        driver.parse_dimacs_result.return_value = SimpleNamespace(
            status=SimpleNamespace(value="feasible"), objective_value=2, assignment=(1, -2, 3),
        )
        with patch.object(upstream_solver_io, "_claasp_attribute", side_effect=(write, cost, driver)):
            self.assertEqual(upstream_solver_io.write_wcnf(Path("model.cnf"), [1, 3], source), 3)
            self.assertEqual(upstream_solver_io.verified_wcnf_cost(source, (1, -2, 3)), 2)
            self.assertEqual(upstream_solver_io.read_maxsat_answer("partial log", 3, returncode=None),
                             ("feasible", 2, (1, -2, 3)))
        write.assert_called_once_with(Path("model.cnf"), [1, 3], source)
        driver.parse_dimacs_result.assert_called_once_with("partial log", variables=3, returncode=None)

    def test_a_missing_driver_dependency_does_not_silently_enable_legacy_behavior(self):
        with patch.object(upstream_solver_io, "import_module", side_effect=ModuleNotFoundError(name="rich")):
            with self.assertRaises(ModuleNotFoundError):
                upstream_solver_io.maxsat_command("open-wbo", Path("model.wcnf"), options=())
