"""Coverage for campaign expansion and cross-campaign repeat identity."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from schemas.campaign import expand_campaign
from scripts.claasp_bench.archive_replay import load_archive
from scripts.claasp_bench.campaign import approved_blocks, recipe, trial_blocks
from scripts.claasp_bench.loader import load_benchmarks
from scripts.claasp_bench.socket_option_portfolio import qualification_report

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = Path("benchmarks/campaign-example/campaign.json")


class CampaignTests(unittest.TestCase):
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
        with patch("scripts.claasp_bench.campaign.time.monotonic", side_effect=[0, 100]):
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
            workers = replay["worker_argv"]
            self.assertEqual([(w["cpu"], w["seed"]) for w in workers], list(zip(range(64, 96), range(33, 65))))
            flag = "--seed=" if trial["solver"]["engine"] == "kissat" else "-rnd-seed="
            self.assertTrue(all(f"{flag}{worker['seed']}" in worker["argv"] for worker in workers))
            self.assertNotIn("--cpu", replay["commands"][-1])

    def test_socket_qualification_rejects_overlap_and_timing_failures(self):
        evidence = REPO / "results/evidence/solver-options-32-core/open-wbo.json"
        saved = json.loads(evidence.read_text())
        rows = saved["rows"]
        cpus = saved["socket1"]
        self.assertTrue(qualification_report(rows, cpus, 63, 20)["passed"])
        for key, value in [("overlap", .79), ("ratio", 1.11), ("companion_ratio", .89), ("valid", False)]:
            rejected = deepcopy(rows)
            rejected[0][key] = value
            self.assertFalse(qualification_report(rejected, cpus, 63, 20)["passed"])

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
