"""Check control cases before starting measured trials."""

from dataclasses import dataclass
from math import isclose

from scripts.results import write_json


@dataclass(frozen=True)
class KnownAnswer:
    status: str
    objective: int | float | None = None
    tolerance: float = 0.0

    def matches(self, status, objective):
        if status != self.status:
            return False
        if self.objective is None or not self.tolerance:
            return objective == self.objective
        return objective is not None and isclose(
            objective, self.objective, rel_tol=0.0, abs_tol=self.tolerance
        )


def run_known_answer_checks(output, checks):
    """Run each adapter's control and compare its verified status and objective."""
    rows = []
    try:
        for label, expected, run in checks:
            row, objective = run()
            rows.append(row)
            if not expected.matches(row["status"], objective):
                raise ValueError(
                    f"known-answer control failed for {label}: expected {expected.status}"
                    f" with objective {expected.objective}, got {row['status']} with objective {objective}"
                )
    finally:
        if rows:
            write_json(output / "control-results.json", rows)
