# Kissat and Open-WBO strategy study

Use two separate AMD EPYC 7763 containers. Assign all Kissat trials to one
container and all Open-WBO trials to the other. Run one timed trial at a
time on each container, after checking host load, CPU affinity and memory
limits. Keep the bare-metal Gurobi sweep as a separate campaign.

## Configurations

- **Kissat 4.0.4** compares the default, `--sat`, `--unsat`, and
  `--eliminate=false` on weight-threshold decisions. Report feasible and
  infeasible decisions separately.
- **Open-WBO** uses the same binary and OLL algorithm as the first trail
  comparison. Screen the current `-rnd-freq=0.01` and `-rnd-freq=0`,
  with learned-clause minimization at its default or with `-no-lcm`.
  Keep the same WCNF objective and verify each returned optimum.

Freeze the one-core inputs and binary hashes with
`scripts/prepare-option-screen.py`. Stage the benchmark package, solver,
plan, and models together with `scripts/run-option-screen.sh`. After
checking load and CPU topology, launch the script on the selected CPU
with `nohup setsid nice -n 19` as a detached job. The launcher tests every
configuration on a known control and records exact flags, seeds,
affinity, limits, input hashes, peak RSS, and the container platform.
Use `scripts/sync-option-screen.sh` on the client to copy the logs and
checkpoints every 15 minutes.

## Workload and time budget

| Phase | Cases per solver | Trials per solver | Serial solver-time ceiling per container |
|---|---:|---:|---:|
| One-core screen | 12 existing, four configurations, three seeds | 144 | 12 h |
| One-core confirmation | 12 held out, default and up to two finalists, three seeds | 108 | 9 h |
| Core scaling | 8 preselected from the confirmation cohort, default and one finalist, three seeds at 4, 8 and 32 cores | 144 | 12 h |

The phases run on both containers concurrently. With 300 seconds per trial,
the three phases allocate up to 33 hours per container, plus setup and
verification. Use the first two phases if the time available is closer to
one day. Use seeded portfolios for scaling single-threaded solvers.

- **Kissat screen** uses the nine threshold cases from the first trail
  comparison, SPECK-07 at thresholds 17 and 18, and the three-round
  Keccak-800 threshold-22 case.
- **Kissat confirmation** uses six fresh fixed-mask pairs across PRESENT,
  SIMON and Ascon. For each endpoint pair, include a threshold with a
  verified trail and one below its minimum feasible integer threshold.
  The confirmation manifest freezes two endpoint pairs per primitive,
  sampled with a fixed seed at six PRESENT rounds, nine SIMON rounds
  and two Ascon rounds. Kissat and Z3 agree on the lower decisions.
- **Open-WBO screen** uses the nine optimization cases from the first
  trail comparison and SPECK-32/64 differential cases at 5, 7 and
  8 rounds.
- **Open-WBO confirmation** uses PRESENT at 6 and 8 rounds in both
  differential and linear analysis, SIMON at 9 and 11 rounds in both
  analyses, two new fixed-mask Ascon cases, and SPECK-32/64 at 10 and
  11 rounds. The confirmation manifests fix the exact endpoints and
  input hashes before any confirmation timing. The endpoint generation
  procedure uses the case parameters and a fixed seed and was run after
  the screening results were known.

The confirmation compares Kissat default, `--sat`, and `--unsat`;
Open-WBO default, `-no-lcm`, and `-no-lcm -rnd-freq=0`. The Open-WBO
default is the existing campaign baseline with `-rnd-freq=0.01`.
In the dashboard, use the **Solver options screen** campaign with
**Decide weight threshold** for Kissat or **Minimize trail weight** for
Open-WBO. The **Solver Configuration** filter selects named variants.

## Comparison and publication

Use the same model, core budget, time cap and seed across variants.
Interleave configuration order within each case and seed. Rank by the
number of conclusive outcomes first, then by normalized PAR2, which
charges timeouts twice the cap. Report paired speed ratios on runs that
both configurations complete. Keep screening and confirmation results
separate and discuss general-purpose improvements only within the
tested cohort. Performance profiles and the database should show each
configuration as a distinct entry and identify the container platform.
Cross-check claimed optima and negative decisions before publication.
The launcher checks feasibility and the reported cost against all hard
and soft clauses, and labels independent proof verification separately.

Save a result after every trial and copy checkpoints and logs to the Mac
at least every 15 minutes. Publish verified manifests, results and
memory measurements with the solver configuration metadata. Any new
job requires the user's go-ahead.

## Kissat Keccak-800 follow-up

Compare default, `--sat`, and `--unsat` on three- and four-round linear
trail decisions at weights 12, 14, 16, 18, 20 and 22. The three-round
weight-22 case is a positive control from the options screen. The other
thresholds test whether the improvement transfers across bounds and
round counts. Reuse the screened Kissat build and freeze the exact
CLAASP v5 input digests before running.

Use one CPU, 300 seconds per trial and a nine-hour campaign budget.
The frozen seed order covers every case once before advancing to the
next seed. Each case and seed is an indivisible block of three variants.
Stop starting blocks when the remaining budget cannot accommodate all
three trials. Compare coverage and paired timings within completed
blocks and report the two round counts separately.
