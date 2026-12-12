# Archived campaign replay

The archive manifests link each original measurement to its case definition.
They refer to published result bundles, which remain the source of the
original outcomes and timing. The runner describes an archived slot using
the same trial fields as a new campaign. A replay selects one such slot
and uses the shared trial loop with the historical solver environment.
GitHub Actions lists the archive slots without scheduling benchmarks.
Replay results go to a separate output directory.

Use **Full Database → Reproduce** for the pinned checkout, slot, and
commands. Use `python3 -u scripts/run_campaign.py preview MANIFEST`
to list the slots without running any solvers.

## CLAASP v5 on bare metal

Supply the pinned CLAASP checkout in `--claasp-source`. Use the
**Reproduce** commands with `--prepare-only` to generate and verify the
LP, CNF, SMT-LIB, MiniZinc, or weighted CNF input without a solver.
The renderer also restores the archived weight restriction when the
original trial used a shared weighted model.

For a solver replay, set `NATIVE_SUITE_ROOT` to the historical native suite
directory. It must provide the original solver kernels, `run-plan.json`,
and the solver installations and Python packages they use. The suite on
the native benchmark host supplies `native_smoke.py`,
`run_remaining.py`, `craft08_campaign.py`, `threshold.py`,
`portfolio.py`, and `scip_runner.py`. The first trail comparison also
requires its staged portfolio and SCIP tools in `NATIVE_TOOL_ROOT`.
A licensed Gurobi installation is required for its archived trials.
The replay checks the recorded CPU affinity and executable digest where
the archive supplies one. Users need access to the historical native tool
bundle to replay solver execution.

CRAFT-08 uses the original 1,800-second limit. Its selected model digests
are stored as `staged_input_sha256`. The Innovium and Gurobi executable
pins for that campaign come from the corresponding original trial
records.

## CLAASP v3.2.0 on Docker

The export identifies CLAASP v3.2.0 and the benchmark method, parameters,
solver settings, and limits. Its historical case definitions match the
pinned harness snapshot in the manifest. The original runner used the
mutable image tag `tiicrc/claasp-base:latest`, and the export contains
neither its resolved digest nor the CLAASP source commit.

Set `CLAASP_V32_IMAGE` to an immutable image reference containing a
compatible v3.2.0 environment. Replay uses the archived case, checks
the selected solver against the recorded registry entry, and runs that
one solver. Model generation happens inside the recorded CLAASP API
call. The replay reproduces the recorded workload and solver settings.
The source commit and image bytes of the historical environment remain
unverified.
