"""Use CLAASP's public solver I/O, including compatibility with archived pins."""

from collections import Counter
from importlib import import_module
from pathlib import Path


def _claasp_attribute(module_name, attribute):
    try:
        module = import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name and (error.name == module_name or module_name.startswith(error.name + ".")):
            return None
        raise
    return getattr(module, attribute, None)


def _kissat_driver():
    driver = _claasp_attribute("claasp.drivers.solvers.kissat", "KissatSolver")
    return driver if driver is not None and hasattr(driver, "command") else None


def _maxsat_driver():
    return _claasp_attribute("claasp.drivers.solvers.maxsat", "MaxSATSolver")


def kissat_command(binary, source, *, seed=None, options=()):
    driver = _kissat_driver()
    if driver is not None:
        return driver(str(binary)).command(source, seed=seed, options=options)
    seed_options = [] if seed is None else [f"--seed={seed}"]
    return [str(binary), *seed_options, *options, str(source)]


def read_kissat_answer(output, returncode):
    driver = _kissat_driver()
    if driver is not None:
        status, literals = driver.parse_dimacs_result(output, returncode=returncode)
        return ("sat" if status.value == "satisfiable" else "unsat"), literals

    if returncode not in {10, 20}:
        raise ValueError(f"unexpected Kissat exit {returncode}")
    status = "sat" if returncode == 10 else "unsat"
    lines = output.splitlines()
    expected = "s SATISFIABLE" if status == "sat" else "s UNSATISFIABLE"
    if expected not in lines:
        raise ValueError("Kissat status disagrees with its exit code")
    literals = None if status == "unsat" else tuple(
        int(bit) for line in lines if line.startswith("v ") for bit in line[2:].split() if bit != "0"
    )
    return status, literals


def maxsat_command(binary, source, *, options):
    driver = _maxsat_driver()
    if driver is not None:
        return driver(str(binary), options=options).command(source)
    return [str(binary), *options, str(source)]


def read_maxsat_answer(output, variables, *, returncode=0):
    driver = _maxsat_driver()
    if driver is not None:
        result = driver.parse_dimacs_result(output, variables=variables, returncode=returncode)
        return result.status.value, result.objective_value, result.assignment
    return _legacy_read_maxsat_answer(output, variables)


def write_wcnf(source, weights, destination):
    write = _claasp_attribute("claasp.representations.constraints.sat.weighted_dimacs", "write_weighted_dimacs")
    return (write or _legacy_write_wcnf)(source, weights, destination)


def verified_wcnf_cost(source, assignment):
    cost = _claasp_attribute("claasp.representations.constraints.sat.weighted_dimacs", "weighted_dimacs_cost")
    return cost(source, assignment) if cost is not None else None


# Older pinned CLAASP checkouts predate the staged DIMACS APIs.

def _legacy_write_wcnf(cnf: Path, weights: list[int], destination: Path) -> int:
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


def _legacy_read_maxsat_answer(output: str, variables: int) -> tuple[str, int | None, list[int] | None]:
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
