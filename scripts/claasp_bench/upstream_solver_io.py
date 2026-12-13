"""Use CLAASP's public solver I/O, including compatibility with archived pins."""

from importlib import import_module

from . import maxsat as legacy_maxsat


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


def kissat_command(binary, source, *, seed, options=()):
    driver = _kissat_driver()
    if driver is not None:
        return driver(str(binary)).command(source, seed=seed, options=options)
    return [str(binary), f"--seed={seed}", *options, str(source)]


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
    return legacy_maxsat.read_answer(output, variables)


def write_wcnf(source, weights, destination):
    write = _claasp_attribute("claasp.representations.constraints.sat.weighted_dimacs", "write_weighted_dimacs")
    return (write or legacy_maxsat.write_wcnf)(source, weights, destination)


def verified_wcnf_cost(source, assignment):
    cost = _claasp_attribute("claasp.representations.constraints.sat.weighted_dimacs", "weighted_dimacs_cost")
    return cost(source, assignment) if cost is not None else None
