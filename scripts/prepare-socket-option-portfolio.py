#!/usr/bin/env python3
"""Freeze the 32-core portfolios using already staged model and solver bytes."""

import argparse
import json
from pathlib import Path
import shutil
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from claasp_bench.option_screen import cases_suffix, sha256_file, write_json

PLANS = {
    "kissat": {
        "control": "des-linear-04r-w08", "answer": {"expected_status": "sat"},
        "finalist": "sat",
        "prefixes": ("present-80-linear-06r-fixed-s1-", "present-80-linear-06r-fixed-s2-",
                     "simon-32-64-linear-09r-fixed-s1-", "ascon-linear-02r-fixed-s1-"),
    },
    "open-wbo": {
        "control": "present-80-linear-07r", "answer": {"expected_status": "optimal", "objective": 12},
        "finalist": "no-random-branching-no-lcm",
        "prefixes": ("present-80-differential-06r", "present-80-differential-08r", "present-80-linear-08r",
                     "simon-32-64-linear-09r", "simon-32-64-linear-11r", "simon-32-64-differential-11r",
                     "speck-10", "speck-11"),
    },
}


def prepare(root, staged_screen, staged_confirmation):
    for solver, settings in PLANS.items():
        screen = staged_screen / solver
        confirmation = staged_confirmation / solver
        folder = root / solver
        (folder / "models").mkdir(parents=True)
        shutil.copytree(confirmation / "bin", folder / "bin")
        shutil.copytree(REPO / "claasp_bench", folder / "claasp_bench", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(REPO / "scripts/run-socket-option-portfolio.sh", folder)
        first = json.loads((screen / "plan.json").read_text())
        second = json.loads((confirmation / "plan.json").read_text())
        if first["binary_sha256"] != second["binary_sha256"] or first["claasp_revision"] != second["claasp_revision"]:
            raise ValueError("screen and confirmation require the same build and CLAASP revision")
        cases = [case for case in second["cases"] if case["id"].startswith(settings["prefixes"])]
        if len(cases) != 8:
            raise ValueError(f"{solver}: expected eight frozen cases")
        control = {**next(c for c in first["cases"] if c["id"] == settings["control"]), **settings["answer"]}
        suffix = cases_suffix(solver)
        for stage, case in [(screen, control), *((confirmation, case) for case in cases)]:
            name = f"{case['id']}.{suffix}"
            if sha256_file(stage / "models" / name) != case["sha256"]:
                raise ValueError(name + " hash differs")
            shutil.copy2(stage / "models" / name, folder / "models" / name)
        write_json(folder / "plan.json", {
            "campaign": "solver_options_32_core", "solver": solver,
            "configurations": ["default", settings["finalist"]],
            "binary_sha256": second["binary_sha256"], "claasp_revision": second["claasp_revision"],
            "control": control, "cases": cases,
        })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("root", "screen", "confirmation"):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    prepare(args.root, args.screen, args.confirmation)
