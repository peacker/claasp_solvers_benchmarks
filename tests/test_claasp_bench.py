from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.claasp_bench.cli import main
from scripts.claasp_bench.loader import BENCHMARK_FILE_NAME_RE, check_file_names, load_benchmarks
from scripts.claasp_bench.results import load_result_records
from schemas.taxonomy import PRIMITIVES, TAXONOMY


ROOT = Path(__file__).resolve().parents[1]


class ClaaspBenchTests(unittest.TestCase):
    def test_benchmark_file_names_follow_naming_convention(self) -> None:
        bad = check_file_names(ROOT / "benchmarks")
        self.assertEqual(
            bad,
            [],
            msg="Non-standard benchmark file names:\n" + "\n".join(bad),
        )

    def test_benchmark_file_name_pattern_accepts_valid_names(self) -> None:
        valid = [
            # minimal: rounds only
            "speck_differential_find_one_r5b32k64_sat.json",
            # full params: rounds + block + key
            "aes_linear_find_optimal_r2b128k128_milp.json",
            # rounds + block + key + weight
            "present_differential_find_all_fixed_weight_r3b64k80_cp.json",
            # state-based primitive (permutation): rounds + state
            "gimli_differential_find_one_r2s384_smt.json",
            # modifier before params
            "ascon_linear_find_all_fixed_weight_unsat_r2s320w1_all_models.json",
            "speck_differential_find_all_fixed_weight_multicores_r2b32k64w1_all_models.json",
            # two modifiers
            "speck_differential_find_all_fixed_weight_multicores_unsat_r3b8k16w1_all_models.json",
            # optional note at the end
            "speck_differential_find_one_r5b32k64_sat_v2.json",
            "aes_linear_find_optimal_r2b128k128_milp_strong_rc.json",
            # other analyses and tasks
            "cipher_impossible_differential_find_one_r4b64k128_sat.json",
            "cipher_rotational_xor_enumerate_r6b64_all_models.json",
        ]
        for name in valid:
            with self.subTest(name=name):
                self.assertIsNotNone(BENCHMARK_FILE_NAME_RE.match(name), f"Should match: {name}")

    def test_benchmark_file_name_pattern_rejects_invalid_names(self) -> None:
        invalid = [
            # legacy / free-form names
            "claasp_import.json",
            "taxonomy_examples.json",
            "speck_nightly_sat.json",
            # missing analysis
            "aes_find_one_r2b128k128_all_models.json",
            # uppercase
            "SPECK_differential_find_one_r5b32k64_sat.json",
            # missing params slot entirely
            "speck_differential_find_one_sat.json",
            # missing solver scope
            "speck_differential_find_one_r5b32k64.json",
            # params not starting with r
            "speck_differential_find_one_b32k64_sat.json",
            # unknown analysis
            "speck_unknown_analysis_find_one_r5b32k64_sat.json",
        ]
        for name in invalid:
            with self.subTest(name=name):
                self.assertIsNone(BENCHMARK_FILE_NAME_RE.match(name), f"Should not match: {name}")

    def test_fixture_manifests_cover_representative_taxonomy(self) -> None:
        benchmarks = load_benchmarks(ROOT / "tests" / "fixtures")
        self.assertGreaterEqual(len(benchmarks), 4)
        families = {benchmark.primitive_family for benchmark in benchmarks}
        goals = {benchmark.goal for benchmark in benchmarks}
        analyses = {benchmark.analysis for benchmark in benchmarks}
        self.assertIn("ARX", families)
        self.assertIn("bit_based_SPN", families)
        self.assertIn("word_based_SPN", families)
        self.assertIn("permutation", families)
        self.assertIn("find_one_trail", goals)
        self.assertIn("enumerate_trails", goals)
        self.assertIn("minimize_trail_weight", goals)
        self.assertIn("differential", analyses)
        self.assertIn("linear", analyses)

    def test_taxonomy_contains_expected_dimensions(self) -> None:
        self.assertIn("decide_weight_threshold", TAXONOMY["goal"])
        self.assertIn("prove_bound", TAXONOMY["goal"])
        self.assertIn("truncated_differential", TAXONOMY["analysis"])
        self.assertIn("boomerang", TAXONOMY["analysis"])
        self.assertIn("Feistel", TAXONOMY["primitive_family"])

    def test_benchmark_fields_use_allowed_values(self) -> None:
        """CI validation: every benchmark JSON uses only taxonomy-approved values."""
        benchmarks = load_benchmarks(ROOT / "benchmarks")
        for b in benchmarks:
            ctx = b.source_path or b.id
            with self.subTest(benchmark=ctx):
                self.assertIn(
                    b.primitive, PRIMITIVES,
                    f"{ctx}: unknown primitive {b.primitive!r} — add it to PRIMITIVES in taxonomy.py",
                )
                self.assertIn(b.primitive_family, TAXONOMY["primitive_family"])
                self.assertIn(b.goal, TAXONOMY["goal"])
                self.assertIn(b.analysis, TAXONOMY["analysis"])
                self.assertIn(b.execution.runner, TAXONOMY["runner"])
                kind = b.execution.task.get("kind", "claasp_import_check")
                self.assertIn(
                    kind, TAXONOMY["kind"],
                    f"{ctx}: unknown kind {kind!r} — add it to TAXONOMY['kind'] in taxonomy.py",
                )
                for fam in b.execution.task.get("solver_families", []):
                    self.assertIn(fam, TAXONOMY["solver_family"])

    def test_socket_budget_balancing_keeps_paired_configurations_together(self) -> None:
        from scripts.claasp_bench.socket_qualification import distribute_by_budget

        jobs = [
            {"id": "a", "seed": 1, "seconds": 300},
            {"id": "b", "seed": 1, "seconds": 600},
            {"id": "a", "seed": 2, "seconds": 300},
            {"id": "c", "seed": 1, "seconds": 120},
        ]
        lanes, budgets = distribute_by_budget(jobs, 6)
        self.assertEqual({job["id"] for job in lanes[0]} & {job["id"] for job in lanes[1]}, set())
        self.assertEqual(sum(budgets), 1320 * 6)
        self.assertEqual(max(budgets), 720 * 6)

    def test_solver_configurations_hold_trial_limits_fixed(self) -> None:
        from scripts.claasp_bench.solver_config import parse_solver_configurations

        raw = {"gurobi": [{"name": "default"}, {"name": "proof", "options": {"MIPFocus": 2, "Cuts": 2}}]}
        default, proof = parse_solver_configurations(raw, ["gurobi"])["gurobi"]
        self.assertEqual(default.options, {})
        self.assertEqual(proof.options, {"Cuts": 2, "MIPFocus": 2})
        with self.assertRaises(ValueError):
            parse_solver_configurations({"gurobi": [{"name": "short", "options": {"TimeLimit": 1}}]}, ["gurobi"])
        with self.assertRaises(ValueError):
            parse_solver_configurations({"gurobi": [{"name": "proof"}, {"name": "proof"}]}, ["gurobi"])

    def test_peak_memory_distinguishes_native_and_portfolio_measurements(self) -> None:
        from scripts.claasp_bench.peak_memory import collect_peak_memory

        with tempfile.TemporaryDirectory() as tmp:
            trial = Path(tmp)
            (trial / "resource.txt").write_text("max_rss_kib=5120\n")
            self.assertEqual(collect_peak_memory(trial, "scip", 4), {"process_peak_rss_kib": 5120})
            portfolio = trial / "q00" / "portfolio"
            portfolio.mkdir(parents=True)
            (portfolio / "worker-00.time").write_text("max_rss_kib=3072\n")
            report = portfolio / "result.json"
            report.write_text('{"workers": [{}, {}, {}, {}], "sampled_peak_sum_solver_rss_kib": 4096}')
            self.assertEqual(collect_peak_memory(trial, "kissat", 4), {"portfolio_sampled_peak_rss_kib": 4096})
            self.assertEqual(collect_peak_memory(trial, "kissat", 1), {"process_peak_rss_kib": 3072})
            report.write_text('{"workers": [{}, {}, {}, {}], "sampled_peak_sum_solver_rss_kib": null}')
            self.assertEqual(collect_peak_memory(trial, "kissat", 4), {})

    def test_native_name_keeps_campaign_and_stable_id(self) -> None:
        from scripts.claasp_bench.metadata import BARE_METAL_PLATFORM, annotate_bare_metal
        from scripts.claasp_bench import worker

        self.assertTrue(callable(worker.run_worker))
        record = {
            "benchmark_id": "pilot_05_speck-07", "tier": "pilot",
            "primitive": "Speck-32/64", "analysis": "differential",
            "goal": "minimize_trail_weight",
            "parameters": {"number_of_rounds": 7}, "model_family": "MAXSAT",
            "execution": {
                "solver": "open-wbo", "runner": "lab-node", "host": "lab-node",
                "machine": {"node": "lab-node", "cpu_model": "AMD EPYC 7763 64-Core Processor"},
                "protocol": "lab-node-v5-pilot-300s",
            },
            "run_date_source": "Lab-node result-file timestamp",
            "verification": {"error": "Connection closed by lab-node"},
            "provenance": {"source_case": "speck-07"},
        }
        annotate_bare_metal(record)
        annotate_bare_metal(record)
        self.assertEqual(record["benchmark_id"], "pilot_05_speck-07")
        self.assertEqual(record["execution"]["runner"], "bare_metal")
        self.assertEqual(record["execution"]["host"], BARE_METAL_PLATFORM)
        self.assertEqual(record["execution"]["machine"]["node"], BARE_METAL_PLATFORM)
        self.assertEqual(record["execution"]["protocol"], "bare-metal-v5-pilot-300s")
        self.assertEqual(record["run_date_source"], "Bare-metal result-file timestamp")
        self.assertEqual(record["verification"]["error"], f"Connection closed by {BARE_METAL_PLATFORM}")
        self.assertEqual((record["tier"], record["campaign"]), ("extended", "pilot"))
        self.assertEqual(record["benchmark_name"],
                         "extended_speck_32_64_xor_differential_find_minimum_weight_r7b32k64_maxsat_open_wbo")

    def test_run_report_and_site_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            results_dir = tmp_path / "results"
            site_dir = tmp_path / "site"
            report_path = tmp_path / "report.md"

            self.assertEqual(
                main(["run", str(ROOT / "tests" / "fixtures"), "--output", str(results_dir), "--runner", "synthetic"]),
                0,
            )
            records = load_result_records(results_dir)
            self.assertEqual(len(records), 4)
            self.assertIn("cipher", records[0])
            self.assertIn("build_time_seconds", records[0]["timing"])
            self.assertIn("solver_output", records[0])

            self.assertEqual(main(["report", str(results_dir), "--output", str(report_path)]), 0)
            report = report_path.read_text(encoding="utf-8")
            self.assertIn("CLAASP Benchmark Report", report)
            self.assertIn("Speck-32/64", report)
            self.assertIn("Cipher Parameters", report)
            self.assertIn("Architecture", report)
            self.assertIn("CLAASP Output", report)
            self.assertIn("Solver Output", report)

            self.assertEqual(main(["site", str(results_dir), "--output", str(site_dir)]), 0)
            self.assertTrue((site_dir / "index.html").exists())
            self.assertTrue((site_dir / "results.json").exists())
            app_js = (site_dir / "app.js").read_text(encoding="utf-8")
            index_html = (site_dir / "index.html").read_text(encoding="utf-8")
            self.assertIn("primitive_family", app_js)
            self.assertIn("cipherParameters", app_js)
            self.assertIn("buildColumnControls", app_js)
            self.assertIn("renderBenchmarkSummary", app_js)
            self.assertIn("solver_output", app_js)
            self.assertIn("column-controls", index_html)
            self.assertIn("Benchmark Summary", index_html)


if __name__ == "__main__":
    unittest.main()
