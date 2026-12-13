"""Audit the structure and completeness of every published trial record."""

from collections import Counter, defaultdict
import json
from pathlib import Path
import unittest

REPO = Path(__file__).resolve().parents[1]


def inspect(value, field, shapes, missing):
    if isinstance(value, dict):
        shapes[field][tuple(sorted(value))] += 1
        for key, child in value.items():
            inspect(child, f"{field}.{key}" if field else key, shapes, missing)
    elif isinstance(value, list):
        for child in value:
            inspect(child, f"{field}[]", shapes, missing)
    elif value is None or isinstance(value, str) and not value.strip():
        missing.add(field)


class PublishedResultConsistencyTests(unittest.TestCase):
    def test_published_results_have_consistent_fields_and_complete_values(self):
        shapes = defaultdict(Counter)
        missing = Counter()
        total = incomplete = 0
        for directory in ("verified", "legacy"):
            for source in sorted((REPO / "results" / directory).rglob("*.jsonl")):
                with source.open() as stream:
                    for line in stream:
                        if not line.strip():
                            continue
                        record = json.loads(line)
                        self.assertIsInstance(record, dict, str(source))
                        empty_values = set()
                        inspect(record, "", shapes, empty_values)
                        total += 1
                        incomplete += bool(empty_values)
                        missing.update(empty_values)
        self.assertGreater(total, 0)

        inconsistent = {field: variants for field, variants in shapes.items() if len(variants) > 1}
        absent_fields = Counter()
        for field, variants in inconsistent.items():
            all_fields = set().union(*variants)
            for keys, count in variants.items():
                for key in all_fields - set(keys):
                    absent_fields[f"{field}.{key}" if field else key] += count
        report = [
            f"Audited {total} published records.",
            f"Found {len(shapes[''])} top-level field sets and {len(inconsistent)} object paths with inconsistent fields.",
            f"{incomplete} records contain a null or blank value.",
            "Most frequent absent fields (object occurrences):",
            *(f"  {name}: {count}" for name, count in absent_fields.most_common(10)),
            "Most frequent null or blank fields (records):",
            *(f"  {name}: {count}" for name, count in missing.most_common(10)),
        ]
        if inconsistent or missing:
            self.fail("\n".join(report))
