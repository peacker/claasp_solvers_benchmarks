"""Select follow-up cases from a completed AMD EPYC 7763 bare metal pilot."""

import argparse
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
from statistics import median

from scripts.loader import iter_manifest_paths
from scripts.results import load_result_records


CONCLUSIVE = {"sat", "unsat", "optimum"}
ENGINES = ["innovium", "gurobi", "scip", "cp-sat", "kissat", "chuffed", "z3"]


def rank(records):
    middle = [row for row in records
              if row["status"] in CONCLUSIVE and 5 <= (row["timing"]["wall_time_seconds"] or 0) <= 120]
    families = len({row["model_family"] for row in middle})
    return (-families, abs(median(row["timing"]["wall_time_seconds"] for row in middle) - 30)
            if middle else float("inf"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    by_case = defaultdict(list)
    for record in load_result_records(args.results):
        by_case[record["benchmark_id"]].append(record)

    selected = {}
    hard_controls = {}
    for path in iter_manifest_paths(args.manifests):
        case = json.loads(path.read_text())
        rows = by_case[case["id"]]
        if len(rows) != len(case["execution"]["engines"]):
            parser.error(f"incomplete pilot for {case['id']}")
        answers = {row["status"] for row in rows if row["status"] in CONCLUSIVE}
        if case["goal"] == "decide_weight_threshold":
            if len(answers) > 1:
                parser.error(f"conflicting conclusive decision answers for {case['id']}")
        else:
            objectives = {row["verification"]["witness"]["objective"] for row in rows if row["status"] == "optimum"}
            if len(objectives) > 1 or answers == {"optimum", "unsat"}:
                parser.error(f"conflicting optimization answers for {case['id']}")
        if not answers:
            if all(row["status"] == "timeout" for row in rows):
                key = (case["goal"], case["analysis"])
                order = (*rank(rows), case["id"])
                if key not in hard_controls or order < hard_controls[key][0]:
                    hard_controls[key] = (order, case, path)
            continue
        key = (case["goal"], case["analysis"], tuple(sorted(answers)) if case["goal"] == "decide_weight_threshold" else ())
        order = (*rank(rows), case["id"])
        if key not in selected or order < selected[key][0]:
            selected[key] = (order, case, path)

    for key, control in hard_controls.items():
        if not any(group[:2] == key for group in selected):
            selected[(*key, ("timeout",))] = control

    args.output.mkdir(parents=True, exist_ok=True)
    for order, case, path in sorted(selected.values()):
        print(case["id"], "middle-range solver families:", -order[0])
        for cores in (1, 8, 32):
            manifest = deepcopy(case)
            manifest["campaign"] = "bare_metal_followup"
            manifest["id"] = f"followup_{case['id'].removeprefix('pilot_')}_{cores:02d}c"
            engines = [engine for engine in ENGINES if engine != "gurobi" or cores <= 8]
            if cores == 1 and case["goal"] != "decide_weight_threshold":
                engines.append("rc2")
            manifest["execution"].update(num_threads=cores, engines=engines)
            output = args.output / f"{path.stem}_cores{cores}.json"
            output.write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
