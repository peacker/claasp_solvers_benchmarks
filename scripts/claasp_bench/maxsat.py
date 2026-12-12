"""Translate a staged integer objective and read MaxSAT solver output."""

from collections import Counter
from pathlib import Path


COMMANDS = {
    "wmaxcdcl": ("wmaxcdcl-2026", "-verb=0"),
    "cashwmaxsat": ("cashwmaxsat-2026", "-v0", "-no-sat", "-m", "-bm", "-no-par", "-no-scip"),
    "uwrmaxsat": ("uwrmaxsat-2026", "-v0", "-no-bin", "-no-sat", "-m", "-bm", "-no-par", "-no-scip"),
    "open-wbo": ("open-wbo-mse2026", "-verbosity=0"),
}


def write_wcnf(cnf: Path, weights: list[int], destination: Path) -> int:
    costs = Counter(weights)
    top = sum(costs.values()) + 1
    with cnf.open() as source, destination.open("w") as target:
        rows = (line.strip() for line in source if line.strip() and not line.startswith("c"))
        marker, kind, variables, clauses = next(rows).split()
        count = int(variables)
        if (marker, kind) != ("p", "cnf") or not costs:
            raise ValueError("invalid staged CNF header or objective")
        if any(not 1 <= index <= count for index in costs):
            raise ValueError("objective index outside DIMACS variables")
        target.write(f"p wcnf {count} {int(clauses) + len(costs)} {top}\n")
        seen = 0
        for row in rows:
            target.write(f"{top} {row}\n")
            seen += 1
        if seen != int(clauses):
            raise ValueError("DIMACS clause count differs from its header")
        for index, cost in costs.items():
            target.write(f"{cost} {-index} 0\n")
    return count


def read_answer(output: str, variables: int) -> tuple[str, int | None, list[int] | None]:
    status = "unknown"
    cost = None
    values = []
    for line in output.splitlines():
        if line.startswith("s "):
            status = {
                "OPTIMUM FOUND": "optimal",
                "UNSATISFIABLE": "infeasible",
                "SATISFIABLE": "feasible",
            }.get(line[2:].strip(), "unknown")
        elif line.startswith("o "):
            cost = int(line[2:].strip())
        elif line.startswith("v "):
            values.extend(line[2:].split())
    if len(values) == 1 and len(values[0]) == variables and set(values[0]) <= {"0", "1"}:
        model = [index if bit == "1" else -index for index, bit in enumerate(values[0], 1)]
    else:
        model = [int(value) for value in values if value != "0"]
    if status == "optimal" and (cost is None or not model):
        raise ValueError("MaxSAT optimum lacks an objective or a witness")
    return status, cost, model or None
