"""Preview, generate, and run benchmark campaigns."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from schemas.campaign import SERVERS, expand_campaign, read_case
from scripts.claasp_bench import archive_replay, balanced_paper
from scripts.claasp_bench.campaign import REPO, ROUTES, add_claasp, generate_input, run, trial_blocks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("preview")
    preview.add_argument("paths", nargs="*", type=Path)
    execution = commands.add_parser("run")
    execution.add_argument("path", type=Path)
    execution.add_argument("--server", required=True, choices=[*SERVERS, *sorted(set(archive_replay.ARCHIVE_SERVERS.values()))])
    execution.add_argument("--trial")
    execution.add_argument("--run-id")
    execution.add_argument("--cpu", type=int)
    execution.add_argument("--output", required=True, type=Path)
    for option in ("claasp-source", "bin-dir", "suite-root", "tool-root"):
        execution.add_argument("--" + option, type=Path)
    execution.add_argument("--legacy-image", help="immutable image explicitly supplied for a v3.2.0 archive replay")
    execution.add_argument("--prepare-only", action="store_true")
    generate = commands.add_parser("generate")
    generate.add_argument("case_path")
    generate.add_argument("output", type=Path)
    generate.add_argument("--solver", choices=ROUTES, required=True)
    generate.add_argument("--claasp-source", type=Path, required=True)
    generate.add_argument("--claasp-revision", required=True)
    common = commands.add_parser("generate-common")
    common.add_argument("case_path")
    common.add_argument("output", type=Path)
    common.add_argument("--claasp-source", type=Path, required=True)
    common.add_argument("--claasp-revision", required=True)
    args = parser.parse_args()
    if args.command == "preview":
        for path in args.paths or sorted((REPO / "benchmarks").rglob("campaign.json")):
            if "archive" in json.loads((REPO / path).read_text()):
                spec, grid = archive_replay.load_archive(REPO, path)
                trials = [{"slot_id": slot, "case_path": case, "case_id": row["benchmark_id"],
                           "server": spec["servers"][0], "solver": row["execution"]["solver"],
                           "seed": row["execution"].get("seed"), "cores": row["execution"].get("num_threads")}
                          for slot, (case, row) in grid.items()]
                print(json.dumps({"campaign": spec["id"], "trials": trials}, sort_keys=True))
                continue
            spec, trials = expand_campaign(REPO, path)
            if "schedule" in spec:
                trials = [trial for server in spec["servers"]
                          for block in trial_blocks([t for t in trials if t["server"] == server], spec["schedule"])
                          for trial in block]
            print(json.dumps({"campaign": spec["id"], "trials": trials}, sort_keys=True))
    elif args.command == "generate":
        add_claasp(args.claasp_source, args.claasp_revision)
        data, case = read_case(REPO, args.case_path)
        print(generate_input(case, data, args.solver, args.output))
    elif args.command == "generate-common":
        add_claasp(args.claasp_source, args.claasp_revision)
        data, case = read_case(REPO, args.case_path)
        print(json.dumps(balanced_paper.generate_case(data, case, args.output), sort_keys=True))
    elif "archive" in json.loads((REPO / args.path).read_text()):
        spec, grid = archive_replay.load_archive(REPO, args.path)
        archive_replay.run_archived(REPO, args, spec, grid)
    else:
        if args.claasp_source is None or args.bin_dir is None or args.prepare_only or args.legacy_image:
            parser.error("declarative runs require --claasp-source and --bin-dir")
        run(args)


if __name__ == "__main__":
    main()
