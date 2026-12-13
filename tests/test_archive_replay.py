"""Check archived campaign coverage and replay input gates without starting solvers."""

import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import run_campaign
from scripts.execution.runner import DockerRunner
from scripts.loader import load_benchmarks
from scripts.replay import archive_replay
from scripts.replay.worker import run_worker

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

    def test_archived_trial_descriptions_keep_slots_and_use_the_campaign_fields(self):
        _, declared, _ = run_campaign.plan_campaign(Path("benchmarks/campaign-example/campaign.json"))
        for path in sorted((ROOT / "benchmarks" / "archived").glob("*/campaign.json")):
            with self.subTest(manifest=path.parent.name):
                spec, trials, grid = run_campaign.plan_campaign(path)
                self.assertEqual([t["slot_id"] for t in trials], list(grid))
                for trial in trials:
                    row = grid[trial["slot_id"]][1]
                    self.assertEqual(trial.keys(), declared[0].keys())
                    self.assertEqual(trial["solver"].keys(), declared[0]["solver"].keys())
                    self.assertEqual(trial["solver"]["engine"], row["execution"]["solver"])
                    self.assertEqual(trial["settings_id"], row["settings_id"])
                    self.assertEqual(trial["slot_id"], row["trial_slot"])
                    self.assertEqual(trial["server"], spec["servers"][0])

    def test_archived_replay_dispatches_and_records_through_the_shared_loop(self):
        for protocol, folder in (("claasp-v32", "claasp-v32"), ("bare-metal", "linear-calibration"), ("craft08", "craft08")):
            with self.subTest(protocol=protocol), TemporaryDirectory() as temp:
                path = Path("benchmarks/archived") / folder / "campaign.json"
                spec, trials, grid = run_campaign.plan_campaign(path)
                selected = trials[0]
                case_path, archived_row = grid[selected["slot_id"]]
                definition = ({}, object()) if protocol == "claasp-v32" else archive_replay.case_definition(
                    ROOT, spec, case_path, archived_row)
                output = Path(temp) / "run"
                args = SimpleNamespace(path=path, trial=selected["slot_id"], server=spec["servers"][0],
                                       output=output, run_id="test-replay", prepare_only=False,
                                       claasp_source=Path(temp))
                measurement = {"schema_version": 1, "benchmark_id": selected["case_id"],
                               "primitive": selected["primitive"], "execution": {}, "status": "sat",
                               "timing": {"wall_time_seconds": 0.125}}
                with patch.object(run_campaign, "execute_trials", wraps=run_campaign.execute_trials) as loop, \
                        patch.object(run_campaign, "add_claasp"), \
                        patch.object(archive_replay, "case_definition", return_value=definition), \
                        patch.object(archive_replay, "prepare_native", return_value=(Path(temp), Path(temp))), \
                        patch.object(archive_replay, "sha256_file", return_value="digest"), \
                        patch.object(archive_replay, "prepare_legacy_replay", return_value=lambda: measurement) as legacy, \
                        patch.object(archive_replay, "prepare_native_replay", return_value=lambda: measurement) as native:
                    run_campaign.run(args)
                loop.assert_called_once()
                self.assertEqual(loop.call_args.args[1].trials, [selected])
                if protocol == "claasp-v32":
                    self.assertEqual(legacy.call_args.args[2], selected)
                    native.assert_not_called()
                else:
                    self.assertEqual(native.call_args.args[1], selected)
                    legacy.assert_not_called()
                result_name = "replay.json" if protocol == "craft08" else "results.jsonl"
                row = json.loads((output / result_name).read_text())
                self.assertEqual(row["replay_of"], selected["slot_id"])
                self.assertEqual(row["trial_slot"], selected["slot_id"])
                self.assertEqual(row["timing"], measurement["timing"])

    def test_rejects_mutable_legacy_docker_tag_before_starting_container(self):
        args = SimpleNamespace(legacy_image="tiicrc/claasp-base:latest")
        with self.assertRaisesRegex(ValueError, "immutable --legacy-image"):
            archive_replay.prepare_legacy_replay(ROOT, args, {}, {}, None)

    def test_legacy_docker_runner_uses_the_replay_worker(self):
        manifest = ROOT / "benchmarks/smoke/aes_differential_find_one_r1b128k128_all_models.json"
        benchmark, = load_benchmarks(manifest)
        runner = DockerRunner(ROOT, image="test-archive-image", mount_source=False)
        with TemporaryDirectory() as temp, patch(
            "scripts.execution.runner.subprocess.run",
            return_value=CompletedProcess([], 1, "", ""),
        ) as docker:
            runner.run(benchmark, Path(temp))
        self.assertEqual(
            docker.call_args.args[0][-4:],
            ["test-archive-image", "bash", "-lc", "sage -python -m scripts.replay.worker /bench/benchmark.json"],
        )

    def test_legacy_worker_filters_to_one_verified_solver(self):
        path = ROOT / "benchmarks/smoke/aes_differential_find_one_r1b128k128_all_models.json"
        archived = {"claasp_version": "v3.2.0", "family": "sat", "solver": "CADICAL_EXT",
                    "metadata": {"version": "1.5.3", "options": []}}
        solvers = [{"family": "sat", "solver_name": name, "version": "1.5.3", "options": []}
                   for name in ["CADICAL_EXT", "KISSAT_EXT"]]
        with TemporaryDirectory() as temp, patch.dict("os.environ", {"CLAASP_BENCH_ARCHIVE_SELECTION": json.dumps(archived)}):
            target = Path(temp) / "result.json"
            with patch("scripts.replay.worker._claasp_version", return_value="v3.2.0"),                     patch("scripts.replay.worker._available_solver_rows", return_value=solvers),                     patch("scripts.replay.worker._monitor_solver",
                          return_value=({"solver_output": {}}, 1)) as monitor:
                run_worker(path, target)
                self.assertEqual(monitor.call_count, 1)
                self.assertEqual(monitor.call_args.args[1], "CADICAL_EXT")
                self.assertEqual(len(json.loads(target.read_text())), 1)
                solvers[0]["version"] = "changed"
                with self.assertRaisesRegex(ValueError, "recorded solver configuration"):
                    run_worker(path, target)
                self.assertEqual(monitor.call_count, 1)
