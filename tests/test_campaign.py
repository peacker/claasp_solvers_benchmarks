"""Coverage for campaign expansion and cross-campaign repeat identity."""

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from schemas.campaign import expand_campaign
from scripts.claasp_bench.campaign import approved_blocks, trial_blocks
from scripts.claasp_bench.loader import load_benchmarks

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = Path("benchmarks/campaign-example/campaign.json")


class CampaignTests(unittest.TestCase):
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
