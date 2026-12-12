"""Check shared report fields without treating archived evidence as a uniform schema."""

import json
from pathlib import Path
import unittest

from scripts.claasp_bench.results import NOT_APPLICABLE, NOT_RECORDED, reported_values


ROOT = Path(__file__).resolve().parents[1]


class ReportedValuesTests(unittest.TestCase):
    def test_all_published_rows_have_the_same_complete_report_fields(self):
        records = [json.loads(line) for folder in ("verified", "legacy")
                   for path in (ROOT / "results" / folder).rglob("*.jsonl")
                   for line in path.read_text().splitlines() if line.strip()]
        self.assertTrue(records)
        fields = {
            "wall_time_seconds", "build_time_seconds", "solve_time_seconds",
            "time_to_first_solution_seconds", "proof_time_seconds", "enumeration_time_seconds",
            "objective", "lower_bound", "witness_checked", "input_sha256", "error",
            "peak_memory", "memory_kind", "memory_unit",
        }
        for record in records:
            values = reported_values(record)
            self.assertEqual(set(values), fields, record["benchmark_id"])
            self.assertTrue(all(value is not None and value != "" for value in values.values()),
                            record["benchmark_id"])

    def test_distinguishes_missing_measurements_from_inapplicable_ones(self):
        record = {"status": "unsat", "goal": "decide_weight_threshold", "analysis": "linear",
                  "timing": {"wall_time_seconds": 0, "proof_time_seconds": 0.1},
                  "verification": {"lower_bound": None}, "error": None}
        values = reported_values(record)
        self.assertEqual(values["time_to_first_solution_seconds"], NOT_APPLICABLE)
        self.assertEqual(values["lower_bound"], NOT_APPLICABLE)
        self.assertEqual(values["error"], NOT_APPLICABLE)
        self.assertEqual(values["input_sha256"], NOT_RECORDED)
        self.assertEqual(values["wall_time_seconds"], 0)
        self.assertEqual(values["proof_time_seconds"], 0.1)
        record.update(status="timeout", goal="minimize_trail_weight", timing={"wall_time_seconds": 300})
        values = reported_values(record)
        self.assertEqual(values["time_to_first_solution_seconds"], NOT_RECORDED)
        self.assertEqual(values["lower_bound"], NOT_RECORDED)
        self.assertEqual(values["proof_time_seconds"], NOT_APPLICABLE)

    def test_copies_memory_with_its_scope_and_uses_an_existing_input_checksum(self):
        record = {"status": "sat", "goal": "find_one_trail", "analysis": "linear", "timing": {}, "resources": {},
                  "provenance": {"staged_input_sha256": "abc"}}
        for field, kind, unit in [
            ("process_peak_rss_kib", "Process peak RSS", "KiB"),
            ("portfolio_sampled_peak_rss_kib", "Sampled portfolio peak RSS", "KiB"),
            ("peak_memory_mb", "Legacy memory", "MB"),
        ]:
            record["resources"] = {field: 16}
            values = reported_values(record)
            self.assertEqual((values["peak_memory"], values["memory_kind"], values["memory_unit"]), (16, kind, unit))
            self.assertEqual(values["input_sha256"], "abc")
