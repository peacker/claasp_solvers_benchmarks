"""Check archived campaign coverage and replay input gates without starting solvers."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.claasp_bench import archive_replay
from scripts.claasp_bench.worker import run_worker

ROOT = Path(__file__).resolve().parents[1]


class ArchiveReplayTests(unittest.TestCase):
    def test_all_archive_bundles_expand_without_duplicate_slots(self):
        archived = ROOT / "benchmarks" / "archived"
        counts = {}
        slots = set()
        for manifest in sorted(archived.glob("*/campaign.json")):
            spec, grid = archive_replay.load_archive(ROOT, manifest)
            counts[manifest.parent.name] = len(grid)
            self.assertTrue(slots.isdisjoint(grid))
            slots.update(grid)
            if spec["archive"]["protocol"] == "claasp-v32":
                continue
            for path, row in grid.values():
                archive_replay.case_definition(ROOT, spec, path, row)
        self.assertEqual(counts, {
            "claasp-v32": 492, "craft08": 60, "followup": 306, "linear-calibration": 24,
            "maxsat-overnight": 180, "maxsat-primary": 54, "pilot": 50, "trail-comparison-01": 270,
        })

    def test_rejects_mutable_legacy_docker_tag_before_starting_container(self):
        args = SimpleNamespace(legacy_image="tiicrc/claasp-base:latest")
        with self.assertRaisesRegex(ValueError, "immutable --legacy-image"):
            archive_replay.replay_legacy(ROOT, args, {}, None)

    def test_legacy_worker_filters_to_one_verified_solver(self):
        path = ROOT / "benchmarks/smoke/aes_differential_find_one_r1b128k128_all_models.json"
        archived = {"claasp_version": "v3.2.0", "family": "sat", "solver": "CADICAL_EXT",
                    "metadata": {"version": "1.5.3", "options": []}}
        solvers = [{"family": "sat", "solver_name": name, "version": "1.5.3", "options": []}
                   for name in ["CADICAL_EXT", "KISSAT_EXT"]]
        with TemporaryDirectory() as temp, patch.dict("os.environ", {"CLAASP_BENCH_ARCHIVE_SELECTION": json.dumps(archived)}):
            target = Path(temp) / "result.json"
            with patch("scripts.claasp_bench.worker._claasp_version", return_value="v3.2.0"),                     patch("scripts.claasp_bench.worker._available_solver_rows", return_value=solvers),                     patch("scripts.claasp_bench.worker._monitor_solver",
                          return_value=({"solver_output": {}}, 1)) as monitor:
                run_worker(path, target)
                self.assertEqual(monitor.call_count, 1)
                self.assertEqual(monitor.call_args.args[1], "CADICAL_EXT")
                self.assertEqual(len(json.loads(target.read_text())), 1)
                solvers[0]["version"] = "changed"
                with self.assertRaisesRegex(ValueError, "recorded solver configuration"):
                    run_worker(path, target)
                self.assertEqual(monitor.call_count, 1)
