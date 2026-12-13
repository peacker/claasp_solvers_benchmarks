"""Coverage for campaign expansion and cross-campaign repeat identity."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from schemas.campaign import expand_campaign
from scripts import generate_model, run_campaign
from scripts.claasp_bench import option_screen
from scripts.claasp_bench.archive_replay import load_archive
from scripts.run_campaign import approved_blocks, recipe, trial_blocks
from scripts.claasp_bench.loader import load_benchmarks
from scripts.claasp_bench.socket_option_portfolio import cross_socket_timing_report

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = Path("benchmarks/campaign-example/campaign.json")


class CampaignTests(unittest.TestCase):
    def test_model_generator_preserves_dimacs_and_weighted_dimacs(self):
        case = SimpleNamespace(id="control", parameters={})
        inputs = {
            "kissat": b"p cnf 2 1\n1 0\n",
            "open-wbo": b"p wcnf 2 2 2\n2 1 0\n1 -2 0\n",
        }
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(generate_model, "boolean_relation", return_value=(2, [(1,)], [2])):
            for solver, expected in inputs.items():
                with self.subTest(solver=solver):
                    path = Path(directory) / f"model.{generate_model.cases_suffix(solver)}"
                    generate_model.generate_input(case, {}, solver, path)
                    self.assertEqual(path.read_bytes(), expected)

    def test_all_campaign_manifests_use_a_supported_schema(self):
        seen = set()
        manifests = sorted((REPO / "benchmarks").rglob("campaign.json"))
        self.assertTrue(manifests)
        for path in manifests:
            with self.subTest(campaign=path.relative_to(REPO)):
                raw = json.loads(path.read_text())
                if "archive" in raw:
                    spec, slots = load_archive(REPO, path)
                else:
                    spec, trials = expand_campaign(REPO, path)
                    slots = {trial["slot_id"] for trial in trials}
                    self.assertEqual(len(slots), len(trials))
                self.assertTrue(slots)
                self.assertNotIn(spec["id"], seen)
                seen.add(spec["id"])

    def test_expands_attempts_and_keeps_settings_across_campaigns(self):
        spec, trials = expand_campaign(REPO, EXAMPLE)
        self.assertEqual(len(trials), 16)
        self.assertEqual(len({trial["slot_id"] for trial in trials}), 16)
        self.assertEqual(len({trial["settings_id"] for trial in trials}), 8)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            follow_up = root / EXAMPLE
            follow_up.parent.mkdir(parents=True)
            for case in spec["cases"]:
                target = root / case
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / case, target)
            selected = trials[0]
            spec.update(id="follow-up", cases=[selected["case_path"]], solvers=[selected["solver"]],
                        servers=[selected["server"]], seeds=[70, 71, 72])
            follow_up.write_text(json.dumps(spec))
            _, extra = expand_campaign(root, EXAMPLE)
            self.assertEqual(len(extra), 3)
            self.assertTrue(all(trial["settings_id"] == selected["settings_id"] for trial in extra))
            self.assertTrue({trial["slot_id"] for trial in trials}.isdisjoint(t["slot_id"] for t in extra))
            self.assertEqual(len(load_benchmarks(root / "benchmarks")), 2)

    def test_rejects_nonpositive_core_budget(self):
        spec = json.loads((REPO / EXAMPLE).read_text())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / EXAMPLE
            target.parent.mkdir(parents=True)
            spec["cores"] = [0]
            target.write_text(json.dumps(spec))
            with self.assertRaisesRegex(ValueError, "cores"):
                expand_campaign(root, EXAMPLE)

    def test_budgeted_schedule_preserves_seed_order_and_matches_variants(self):
        path = Path("benchmarks/kissat-keccak-options/campaign.json")
        spec, trials = expand_campaign(REPO, path)
        blocks = trial_blocks(trials, spec["schedule"])
        self.assertEqual(len(blocks), 192)
        self.assertEqual([block[0]["seed"] for block in blocks[:13]], [2] * 12 + [34])
        for block in blocks:
            self.assertEqual(len({trial["case_id"] for trial in block}), 1)
            self.assertEqual(len({trial["seed"] for trial in block}), 1)
            self.assertEqual({trial["solver"]["configuration"] for trial in block},
                             {"default", "sat", "unsat"})
        self.assertEqual({t["slot_id"] for group in blocks for t in group},
                         {t["slot_id"] for t in trials})

    def test_budget_stops_without_starting_a_partial_block(self):
        block = [{"timeout_seconds": 300}] * 3
        progress = {"termination": "all_trials"}
        with patch("scripts.run_campaign.time.monotonic", side_effect=[0, 100]):
            selected = list(approved_blocks([block, block], 1000, 0, progress))
        self.assertEqual(selected, block)
        self.assertEqual(progress["termination"], "campaign_budget")

    def test_portfolio_replay_keeps_worker_seeds_and_socket_selection(self):
        paths = sorted((REPO / "benchmarks/solver-options-32-core").glob("*/campaign.json"))
        self.assertEqual(len(paths), 2)
        for path in paths:
            spec, trials = expand_campaign(REPO, path)
            self.assertEqual(len(trials), 48)
            self.assertEqual(spec["schedule"]["portfolio"]["seeds"], [257, 289, 321])
            trial = next(t for t in trials if t["seed"] == 33)
            replay = recipe(str(path), "ref", trial, "input", "binary", None, worker_cpus=list(range(64, 96)))
            self.assertTrue(replay["generator_url"].endswith("/scripts/generate_model.py"))
            workers = replay["worker_argv"]
            self.assertEqual([(w["cpu"], w["seed"]) for w in workers], list(zip(range(64, 96), range(33, 65))))
            flag = "--seed=" if trial["solver"]["engine"] == "kissat" else "-rnd-seed="
            self.assertTrue(all(f"{flag}{worker['seed']}" in worker["argv"] for worker in workers))
            self.assertNotIn("--cpu", replay["commands"][-1])

    def test_cross_socket_timing_check_rejects_overlap_and_timing_failures(self):
        evidence = REPO / "results/evidence/solver-options-32-core/open-wbo.json"
        saved = json.loads(evidence.read_text())
        rows = saved["rows"]
        cpus = saved["socket1"]
        self.assertTrue(cross_socket_timing_report(rows, cpus, 63, 20)["passed"])
        for key, value in [("overlap", .79), ("ratio", 1.11), ("companion_ratio", .89), ("valid", False)]:
            rejected = deepcopy(rows)
            rejected[0][key] = value
            self.assertFalse(cross_socket_timing_report(rejected, cpus, 63, 20)["passed"])

    def test_common_weight_plan_preserves_case_order_and_randomized_engines(self):
        path = Path("benchmarks/paper-balanced-01/slot-1/campaign.json")
        spec, trials = expand_campaign(REPO, path)
        blocks = trial_blocks(trials, spec["schedule"])
        self.assertEqual(len(blocks), 3)
        self.assertEqual([b[0]["case_path"] for b in blocks], spec["cases"])
        self.assertEqual([t["solver"]["engine"] for t in blocks[0]],
                         ["cp-sat", "roundingsat", "chuffed", "kissat", "scip", "z3", "open-wbo"])
        self.assertTrue(all(len(b) == 7 and all(t["cores"] == 1 and t["seed"] == 1 for t in b)
                            for b in blocks))
        replay = run_campaign.common_weight_recipe(str(path), "ref", trials[0], "input", "binary", 20, "timer")
        self.assertTrue(replay["generator_url"].endswith("/scripts/generate_model.py"))
        self.assertIn("generate-common", replay["commands"][3])

    def test_one_process_controls_follow_selected_solver_settings(self):
        paths = [EXAMPLE, Path("benchmarks/solver-options-screen/kissat/campaign.json")]
        for path in paths:
            spec, trials = expand_campaign(REPO, path)
            selected = [next(t for t in trials if t["solver"]["configuration"] == "sat")]
            for trial_arg in (None, selected[0]["slot_id"]):
                with self.subTest(path=path, selected_slot=trial_arg), tempfile.TemporaryDirectory() as temp:
                    root = Path(temp).resolve()
                    args = SimpleNamespace(output=root, bin_dir=root, claasp_source=root,
                                           server=selected[0]["server"], trial=trial_arg)
                    environment = run_campaign.TrialEnvironment(str(path), "ref", 0, root / "time", None, None, None)
                    events = []

                    def generate(*_):
                        events.append("input")
                        return "input"

                    def control(engine, command, source, directory, seconds, timer):
                        events.append(source.stem)
                        self.assertEqual(engine, "kissat")
                        self.assertIn("--sat", command)
                        return {"status": source.stem.removeprefix("control-"), "objective": None}

                    with patch.object(run_campaign, "unavailable", return_value=None), \
                         patch.object(run_campaign, "add_claasp"), \
                         patch.object(run_campaign, "verify_build", return_value="binary"), \
                         patch.object(run_campaign, "generate_input", side_effect=generate), \
                         patch.object(option_screen, "run_trial", side_effect=control), \
                         patch.object(run_campaign, "run_trial") as solver:
                        run_campaign.prepare_option_trials(args, spec, selected, environment, {})
                        self.assertEqual(events, ["input", "control-sat", "control-unsat"])
                        report = json.loads((root / "control-results.json").read_text())
                        self.assertEqual([row["status"] for row in report], ["sat", "unsat"])
                        solver.assert_not_called()

    def test_option_control_rejects_wrong_objective(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            controls = option_screen.known_answer_controls(
                output, "open-wbo", output / "open-wbo", output / "time", {"default": ()}
            )
            with patch.object(option_screen, "run_trial", return_value={"status": "optimal", "objective": 1}):
                with self.assertRaisesRegex(ValueError, r"expected optimal with objective 2, got optimal with objective 1"):
                    run_campaign.run_known_answer_checks(output, controls)
            report = json.loads((output / "control-results.json").read_text())
            self.assertEqual(report[0]["objective"], 1)

    def test_common_weight_checks_every_engine_and_rejects_wrong_answer(self):
        path = Path("benchmarks/paper-balanced-01/slot-1/campaign.json")
        spec, selected = expand_campaign(REPO, path)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = SimpleNamespace(output=root, bin_dir=root, claasp_source=root)
            environment = run_campaign.TrialEnvironment(str(path), "ref", 0, root / "time", None, None, None)

            def control(_, source, plan, case, engine, directory, seconds):
                self.assertEqual(directory, root / "control" / engine)
                self.assertEqual(seconds, spec["schedule"]["common_weight"]["control_timeout_seconds"])
                return {"status": "optimum", "verification": {"witness": {"objective": case["reference_optimum"]}}}

            with patch.object(run_campaign, "add_claasp"), \
                 patch.object(run_campaign.balanced_paper, "verify_build"), \
                 patch.object(run_campaign, "generate_common_weight_inputs"), \
                 patch.object(run_campaign.balanced_paper, "run_trial", side_effect=control) as solver:
                run_campaign.prepare_common_weight_trials(args, spec, selected, environment)
                self.assertEqual({call.args[4] for call in solver.call_args_list},
                                 {solver["engine"] for solver in spec["solvers"]})
                self.assertEqual(solver.call_count, len(spec["solvers"]))
                (root / "control-results.json").unlink()
                solver.side_effect = None
                solver.return_value = {"status": "timeout", "verification": {"witness": None}}
                with self.assertRaisesRegex(ValueError, "known-answer control failed"):
                    run_campaign.prepare_common_weight_trials(args, spec, selected, environment)
                report = json.loads((root / "control-results.json").read_text())
                self.assertEqual([row["status"] for row in report], ["timeout"])
