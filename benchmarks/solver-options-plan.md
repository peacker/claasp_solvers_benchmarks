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

The one-core confirmation runs are described by the
[Kissat manifest](solver-options-confirmation/kissat/campaign.json) and
[Open-WBO manifest](solver-options-confirmation/campaign.json). Use the
**Reproduce** links in the dashboard's **Full Database** to replay an
individual archived trial. The Kissat recipes require the original Linux
x86-64 executable, staged as `bin/kissat` and checked against the manifest's
SHA-256. The study used [Kissat 4.0.4 source](https://github.com/arminbiere/kissat/tree/8af8e56f174b778aef3aa45af9f739b2a5f492c2).

The [Kissat screen](solver-options-screen/kissat/campaign.json),
[Open-WBO screen](solver-options-screen/open-wbo/campaign.json), and
[Keccak-800 follow-up](kissat-keccak-options/campaign.json) use the shared
manifest runner. Stage the pinned solver and GNU time executables in the
binary directory, with the timer named `gnu-time`. Use a Linux x86-64 host
and a fresh output directory.

```sh
python3 -u scripts/run_campaign.py run MANIFEST --server private-epyc \
  --cpu CPU --claasp-source CLAASP_CHECKOUT --bin-dir BIN_DIR --output OUTPUT
```

The runner regenerates and checks solver inputs before the campaign,
runs solver controls at the start, and interleaves configurations within
each matched case and seed block. The Keccak-800 budget covers the
controls and scheduled trials. The runner starts a block only when the
remaining budget can cover all its trial limits and a small allowance for
overhead. Single-trial replay uses the recorded seed and configuration
without applying the campaign-wide budget.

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

## Concurrent 32-core comparisons

Keep the one-core campaigns on CPU 20. Run the cross-socket timing check
for 32 distinct cores on socket 1 using three matched seed blocks.
Compare the 32-worker control alone on socket 1 with the same control
alongside a single-worker control on a separate physical core on socket 0. Also measure that
single-worker control without the 32-worker load. The existing
CPU 20 workload stays active in both conditions. This checks for
additional interference under campaign conditions.

Require the same answer, at least 80% overlap of the socket 1 control,
a median concurrent-to-baseline ratio within 5%, and every paired
ratio within 10%, on both lanes. Use DES-04 linear at weight 8 for
Kissat and PRESENT-07 free-mask linear optimization for Open-WBO.
The launcher starts the 32-core panel only when its own server passes.
The [Kissat portfolio](solver-options-32-core/kissat/campaign.json) and
[Open-WBO portfolio](solver-options-32-core/open-wbo/campaign.json) run through
the shared manifest runner. Use the original one-core background workload
on CPU 20 to compare timings under the archived conditions. Provide the
pinned Linux solver binary and a fresh output directory. The launcher
selects socket-1 cores and the distinct socket-0 companion from the allowed
CPU topology.

```sh
python3 -u scripts/run_campaign.py run MANIFEST --server private-epyc \
  --claasp-source CLAASP_CHECKOUT --bin-dir BIN_DIR --output OUTPUT
```

The [Kissat timing check](../results/evidence/solver-options-32-core/kissat.json)
and [Open-WBO timing check](../results/evidence/solver-options-32-core/open-wbo.json)
record the archived timing ratios, overlap, and control outcomes for seeds
257, 289, and 321. Individual trial replays repeat the check during
execution preparation. The dashboard lists the archived CPU and solver
arguments for every worker. In each trial, worker slots 0 through 31 use the
base seed plus the slot index, with base seeds 1, 33, and 65.

Use eight held-out cases and three seed blocks for each options pair,
for 48 trials per solver at a 300-second cap. Each trial runs 32
single-threaded, distinctly seeded workers and stops at the first
conclusive answer. Record the winning worker and sampled aggregate
RSS. Compare default with `--sat` for Kissat and with
`-no-lcm -rnd-freq=0` for Open-WBO. Those finalists come from the
option screen. The Kissat fixed-mask cases are fast enough that this
panel primarily measures portfolio overhead.

## Keeping benchmark lanes occupied

Maintain a short queue of frozen, approved batches for each socket.
Record the question, cases, configurations, bounds or reference
answers, time cap, expected duration, and next checkpoint in each
manifest. Keep one core per physical core, reserve the sibling of
any active single-core trial, and check for timing interference before
treating their timing as comparable. Give a reservation for another
project priority over starting the next batch. Stop at a matched
trial boundary when capacity is needed.

1. Use the held-out options and Keccak-800 campaigns to decide which
   strategies deserve more trials. Add 4- and 8-core portfolios
   on cases where one-core runtimes are long enough to measure
   scaling, and report speedup alongside core-seconds spent.
2. Compare complete minimum-weight searches on the same trail
   relation across SAT with weight bounds, MaxSAT, and MILP.
   Measure time to the first verified trail and time to establish
   optimality. Pair fixed and free endpoints across SPN, Feistel,
   and ARX cases.
3. Add fixed-endpoint enumeration and negative decisions with
   checked trail counts or reference bounds. Calibrate on cheap
   cases, then populate the middle runtime range before expanding
   core budgets.

Advance approved manifests after their predecessor's raw logs and
verification records are copied off the server. Keep calibration
and cross-socket timing checks separate from dashboard rankings. Refill the
queue with questions selected from verified results so additional
capacity increases coverage instead of repeating decided comparisons.
