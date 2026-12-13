# CLAASP Solver Benchmark Harness

Automated cryptanalysis benchmarks for [CLAASP](https://github.com/Crypto-TII/claasp) — a Python/Sage library for the algebraic analysis of symmetric cryptographic primitives.

**Live benchmark dashboard:** https://peacker.github.io/claasp_solvers_benchmarks/

Each benchmark encodes a cryptanalytic challenge (XOR differential/linear trail search, bound proving, trail enumeration) for a specific cipher, then runs a solver sweep across all available SAT, SMT, MILP, and CP (MiniZinc) backends. Results are reported as build time, solve time, peak memory, and model size for every (cipher, model, solver) triple.

---

## Repository layout

- [benchmarks/](benchmarks/) holds campaign manifests and protocols.
- [scripts/](scripts/) holds the campaign runner, [model generator](scripts/generate_model.py),
  and verification tools. [Execution](scripts/execution/) handles solver runs
  and preparation checks. [Replay](scripts/replay/) handles archived trials
  and their recorded solver environments.
- [schemas/](schemas/) holds the shared Python definitions for manifests,
  results, and benchmark categories.
- [results/](results/) holds reviewed result bundles under
  `verified/` and historical bundles under `legacy/`.
- [web/](web/) holds the static dashboard generator and assets.
- [docker/](docker/) holds container build recipes.
- [tests/](tests/) holds tests and synthetic fixtures.
- [.github/workflows/](.github/workflows/) holds the CI and Pages workflow.

Run repository CLI commands from the repository root with
`python -m scripts`. Use `_build/` for local output.

## Submit a campaign

Use [the example campaign](benchmarks/campaign-example/campaign.json)
as a template. Add a `campaign.json` under `benchmarks/`, reference the
case manifests, and pin the CLAASP revision and solver builds. Each
case, solver configuration, server profile, core budget, and seed
expands into one trial. List each desired seed once. To request more
attempts, submit a new campaign with the same settings and additional
seeds. Trial IDs distinguish runs, while the settings ID groups
requested configurations across campaigns.

```sh
python3 -u scripts/run_campaign.py preview benchmarks/campaign-example/campaign.json
```

The runner follows four steps for a new campaign or an archived replay.
It validates and expands the manifest, prepares the selected execution,
runs the trials, and saves results as they arrive. Preparation checks
follow the solver and execution settings. Single-process runs use the
same known-answer check for each selected solver configuration. Solver
adapters supply the control inputs and verify the solver output.
When the campaign's CLAASP checkout provides the public staged solver
API, the runner delegates Kissat and MaxSAT command construction and
result parsing to it. Older CLAASP pins use the historical solver I/O.
During execution preparation, portfolios use a cross-socket timing
check. It compares solo and concurrent runs of a control case and
verifies the answer before measured trials begin. Archived replays use
the preparation checks supported by the recorded environment.

CI attaches the expanded trial list to its validation artifacts.
On merge, the campaign workflow runs the GitHub-hosted Linux profile,
stores one reviewed-format JSONL record per attempt under
`results/verified/campaigns/`, and rebuilds the dashboard. Hosts are
identified by their actual architecture in the result. The GitHub job
provisions Kissat at the pinned build used by the example. The native
adapters currently cover one-core Kissat threshold decisions and
one-core Open-WBO minimum-weight optimization. If a requested route
or executable is unavailable, the row states the reason and has no
timing. An exact binary hash is required for Open-WBO.

To run the private EPYC profile with an existing pinned CLAASP checkout
and solvers, run the same launcher on that host:

```sh
python3 -u scripts/run_campaign.py run benchmarks/campaign-example/campaign.json \
  --server private-epyc --claasp-source /path/to/claasp --bin-dir /path/to/bin \
  --output _build/private-campaign
```

Use a fresh output directory. The private runner records each attempt
locally as it completes. Its JSONL can be submitted through the
reviewed result path. In the dashboard's Full Database, **Reproduce**
shows the pinned campaign, case, and generator, the input and binary
hashes, and the commands for that attempt. Supply the matching solver
executable in `bin/` in the checkout before replaying the recipe.
The GitHub run's campaign artifact includes the solver executable,
generated inputs, and solver logs.

## Benchmark taxonomy

Each manifest identifies a task (`goal`), cryptanalytic property (`analysis`), primitive, and instance conditions (`parameters`). For the bare-metal pilot, the manifest specifies the round construction, nonlinear operations, free endpoints, nonzero input condition, key-difference assumption, and any weight limit. An SPN or Feistel construction can be filtered independently of its nonlinear operation and of the primitive family.

| Pilot task | Completion |
|---|---|
| Minimize active S-boxes | A checked truncated differential trail and a matching lower bound |
| Minimize trail weight | A checked exact trail and a matching lower bound |
| Decide a weight threshold | A checked witness within the limit or a solver infeasibility result |

The taxonomy also defines separate goals for bound proofs, verification, completion, endpoint impossibility, endpoint discovery, enumeration, and hull evaluation. The existing legacy workers support differential and linear trail search, optimization, and fixed-weight enumeration. A taxonomy entry alone does not enable an execution route.

Build time, solve wall time, observed workers, and model provenance are recorded separately. Witnesses are checked against the staged LP in integer arithmetic. Solver infeasibility and optimality statuses are recorded as solver conclusions. They do not imply that independent proof certificates were checked.

---

## File naming convention

Every benchmark JSON file must follow this pattern:

```
{primitive}_{analysis}_{task}[_{modifier}]*_{params}_{solver_scope}[_{note}].json
```

| Segment | Position | Description | Allowed values / format |
|---|---|---|---|
| `primitive` | 1 | Lowercase cipher slug | `speck`, `aes`, `ascon`, `present`, `gimli`, … |
| `analysis` | 2 | Cryptanalytic model | `differential`, `linear`, `differential_linear`, `rotational_xor`, `impossible_differential`, `integral`, `truncated_differential`, `division_property`, `boomerang` |
| `task` | 3 | What the benchmark does | `find_one`, `find_optimal`, `minimize_activity`, `decide_threshold`, `find_all_fixed_weight`, `enumerate`, `estimate`, `key_recovery`, `hash_collision` |
| `modifier` | 4 (optional, repeatable) | Expected outcome or execution mode | `unsat`, `multicores` |
| `params` | 5 | Primitive instance: rounds + sizes/weight | `r{N}` always required, then any of `b{N}` (block bits), `k{N}` (key bits), `s{N}` (state bits), `w{N}` (fixed weight), all concatenated without separators |
| `solver_scope` | 6 | Target solver family | `sat`, `milp`, `cp`, `smt`, `all_models` |
| `note` | 7 (optional) | Free-form tag for versioning, disambiguation, etc. | any lowercase snake\_case string, e.g. `v2`, `strong_rc`, `seed42` |

All segments are lowercase and separated by underscores. The params segment uses letter-prefixed numbers concatenated without internal separators: `r5b32k64`, `r2s384`, `r3b64k80w1`.

**Task keyword mapping to `goal`:**

| Filename task | JSON `goal` |
|---|---|
| `find_one` | `find_one_trail` |
| `find_optimal` | `minimize_trail_weight` |
| `minimize_activity` | `minimize_active_sboxes` |
| `decide_threshold` | `decide_weight_threshold` |
| `find_all_fixed_weight` | `enumerate_trails` (fixed weight) |
| `enumerate` | `enumerate_trails` (generic) |
| `estimate` | `estimate_probability` |
| `key_recovery` | `key_recovery` |
| `hash_collision` | `hash_collision` |

**Examples:**

| File name | Reads as |
|---|---|
| `speck_differential_find_one_r5b32k64_sat.json` | Speck-32/64 · XOR differential · find one trail · 5 rounds · SAT |
| `aes_linear_find_optimal_r2b128k128_milp.json` | AES-128 · linear · find optimal (prove bound) · 2 rounds · MILP |
| `ascon_differential_find_all_fixed_weight_unsat_r2s320w1_all_models.json` | Ascon · differential · enumerate fixed-weight-1 · expected UNSAT · 2 rounds, 320-bit state · all model families |
| `speck_linear_find_all_fixed_weight_multicores_r2b8k16w1_all_models.json` | Speck-8/16 · linear · enumerate fixed-weight-1 · multi-core · 2 rounds · all model families |
| `speck_differential_find_one_r5b32k64_sat_v2.json` | same as first row, second version (note: `v2`) |

The naming convention is enforced by `python -m scripts validate benchmarks` (run in CI on every push and pull request) and by the unit test `test_benchmark_file_names_follow_naming_convention`.

---

## Adding a new benchmark

**Adding a benchmark requires only one file change.**

Create a JSON file in the appropriate tier directory:

- `benchmarks/smoke/` — legacy Docker smoke cases
- `benchmarks/extended/` — legacy Docker extended cases
- `benchmarks/pilot/` — native bare-metal calibration cases
- `tests/fixtures/` — deterministic synthetic fixtures (no Docker, used for validation)

### Example: Speck differential find-one, all solver families

Create `benchmarks/smoke/speck_differential_find_one_r3b32k64_all_models.json`:

```json
{
  "id": "smoke_speck_xor_differential_find_one_r3_all_models",
  "tier": "smoke",
  "primitive": "Speck-32/64",
  "primitive_family": "ARX",
  "goal": "find_one_trail",
  "analysis": "differential",
  "parameters": {
    "number_of_rounds": 3,
    "block_bit_size": 32,
    "key_bit_size": 64
  },
  "tags": ["smoke", "docker", "claasp", "speck"],
  "execution": {
    "runner": "docker",
    "solver": "all_available",
    "claasp_image": "tiicrc/claasp-base:latest",
    "timeout_seconds": 300,
    "memory_mb": 2048,
    "expected_status": "sat",
    "kind": "claasp_xor_differential_find_one",
    "available_only": true,
    "solver_families": ["sat", "smt", "milp", "cp"],
    "solver_source": "external",
    "solver_timeout_seconds": 30
  }
}
```

CI validates the manifest, runs fixture checks, and previews the dashboard. Timed v5 benchmarks are run separately on an AMD EPYC 7763 bare-metal server.

### Validation

Before opening a PR, validate locally:

```bash
python -m scripts validate benchmarks
```

---

## Commands

Validate all benchmark definitions:

```bash
python -m scripts validate benchmarks
```

Run deterministic fixture benchmarks (no Docker required):

```bash
python -m scripts run tests/fixtures --output _build/fixtures --runner synthetic
```

Run the smoke benchmark suite with Docker:

```bash
python -m scripts run benchmarks/smoke --output _build/smoke --runner docker
```

Generate reports:

```bash
python -m scripts report results --output _build/report.md
python -m scripts site results --output _site
```

---

## CLAASP v5 on bare metal

[CLAASP_REVISION](CLAASP_REVISION) records the default CLAASP source for
new exports. Campaign manifests and archived records keep their own
revisions. The native runner checks the revision in the staging plan and
verifies model file checksums before solving. The older Docker worker uses
the legacy CLAASP APIs for its smoke and extended manifests.

On the bare-metal server, use a sibling checkout of this harness and the prepared `suite-v1` directory. Add the staging tools and Python packages to `PYTHONPATH`. RC2 uses `python-sat==1.8.dev24` with Glucose 3.

```sh
export PYTHONPATH="$PWD:$PWD/../suite-v1:$PWD/../suite-v1/solvers/python:$PWD/../suite-v1/solvers/pilot-python"
python3 -m scripts.replay.bare_metal benchmarks/pilot \
  --root ../suite-v1 --output ../suite-v1/runs/pilot-v5 --dry-run
python3 -m scripts.replay.bare_metal benchmarks/pilot \
  --root ../suite-v1 --output ../suite-v1/runs/pilot-v5
```

The pilot and follow-up published separate result sets. The [historical launch scripts](https://github.com/peacker/claasp_solvers_benchmarks/tree/5024f66225c786c2337b02dbb2e6ffdf8df0d409/scripts) are available at the revision before their removal.

The pilot uses 10 cases, one physical core, and 300 seconds per solver. Completed runs are resumable from per-trial records. For the follow-up, `python3 -m scripts.replay.bare_metal_followup` selects one conclusive case per task, analysis, and decision outcome, favoring cases completed by multiple solver families in 5–120 seconds. These are calibration follow-ups and should be reported separately from independent evaluation cases. The follow-up can request 1, 8, and 32 cores with three trials per configuration. Gurobi is capped at eight threads on this server, and the RC2 configuration uses one core.

## Continuous benchmark site

GitHub Actions validates manifests, runs fixtures and unit tests, and generates the dashboard. It consumes reviewed result bundles placed in `results/verified/`, checking the CLAASP revision and runner before rendering. Fixture records provide a preview before the first reviewed v5 bundle is published. The server runs benchmarks independently of inbound GitHub access. Published results use the platform label “AMD EPYC 7763 bare metal”.

## Result schema

Each result record contains:

- **Primitive metadata**: `primitive`, `primitive_family`, `goal`, `analysis`
- **Cipher**: CLAASP cipher ID, parameter values, component count
- **Execution**: runner, solver, image, timeout, observed thread count
- **Model family**: derived from the actual solver used (e.g. `SAT`, `MILP`, `CP_MiniZinc`); written per result, not stored in the manifest
- **Timing**: wall time, CPU time, build time, solve time
- **Resources**: peak memory (MB)
- **Model**: variable count, constraint/clause count, file size
- **CLAASP output**: version, method name, model-specific fields
- **Solver output**: version, executable, options, command format
- **Artifacts**: Docker stdout/stderr excerpts, worker details

Missing fields are reported as `NA` in the dashboard and Markdown report.

## Bare-metal linear calibration

The manifests in `benchmarks/linear-calibration/` run serially on one core
with one trial and a 120-second solver cap. The cases progress through three
round counts for PRESENT-80, SIMON-32/64, Ascon, and DES. Inputs must have a
nonzero mask and both endpoint masks are free. Block ciphers use a fixed
all-zero key value.

PRESENT, SIMON, and Ascon compare Gurobi 11 with Open-WBO on minimum linear
trail weight. The objective uses the negative base-2 logarithm of absolute
correlation. DES compares Gurobi and Kissat on weight-at-most-8 decisions
using CLAASP's exact rational correlation product. These DES cases report a
witness weight when SAT and do not report an optimum or optimization bound.

Export from the checkout named by `CLAASP_REVISION`:

```sh
PYTHONPATH=/path/to/pinned/claasp/src python3 scripts/generate_model.py \
  benchmarks/linear-calibration /path/to/staging \
  --claasp-revision "$(cat CLAASP_REVISION)" --kissat /path/to/kissat
```

The exporter checks the clause-to-LP and clause-to-MiniZinc translations,
writes hashes for the staged models, and can smoke-check the CNF witnesses.
On the server, the staging directory contains the pinned CLAASP source under
`src/` and links to the existing suite's `solvers/` and `run-plan.json`.
The original calibration started after MIPLIB completed. The runner checks
returned witnesses against the exported model and replays them against
CLAASP's component semantics outside the solver timer.

## First trail comparison

The frozen manifests in `benchmarks/trail-comparison-01/` define 18
instances at 1, 4, 8, and 32 physical cores, with one 300-second trial per
solver configuration. The five cases whose fastest conclusive calibration
time fell in 10–120 seconds run first at each core budget. The batch includes
free-endpoint linear and differential optimization on PRESENT at 7 rounds
and SIMON at 10 rounds. The differential models fix the key difference
to zero. Linear block-cipher models fix the key value to zero.

For PRESENT-7, SIMON-10, and Ascon-2, the manifests also fix both masks to
a verified optimal trail from calibration. Each includes direct optimization
and feasibility at its proved weight and one below it. DES uses exact
weight-at-most-8 feasibility on all three calibrated round counts.

Optimization uses Innovium, Gurobi, SCIP, and Open-WBO. Feasibility uses
Innovium, Gurobi, Kissat, and Chuffed. Open-WBO, Kissat, and Chuffed use
seeded portfolios at multiple cores. Gurobi runs through 8 cores. The 270
serial trials allocate at most 22 hours and 30 minutes of solver time, plus
setup and verification.

Use the trail exporter above with `benchmarks/trail-comparison-01` to stage
the exact models. The original campaign used the calibration staging layout
and added four-core support to the SCIP and portfolio adapters.

## Solver configurations and the Gurobi strategy sweep

A staged bare-metal manifest can run multiple named configurations of one
engine with the same case ID. For example, with `"engines": ["gurobi"]` use:

```json
"solver_configurations": {
  "gurobi": [
    {"name": "default", "options": {}},
    {"name": "bound_focus", "options": {"MIPFocus": 3}}
  ]
}
```

The runner stores configuration names and strategy parameters in the result
and uses separate trial directories. Case plots, performance profiles, and
the Solver Configuration filter distinguish these runs. Use Solver Options
in Full Database to inspect the parameter values. Thread counts, time
limits, seed, and numerical tolerances are held by the benchmark settings.

The Gurobi sweep replays the exact LPs underlying published bare-metal
Gurobi 11 trials and the first trail comparison. It pairs the default,
each of the three nondefault MIPFocus strategies, aggressive presolve and
cuts, and the latter combined with optimality focus. Runs keep the
original core budget, cap, and seed. Exact duplicate inputs with identical
budgets and seeds are run once and linked back to all original trials.
Archived Docker records without retained LPs need a separate replay.

The original sweep waited for the first trail comparison to finish. It
recorded progress in JSONL and reported matched completion rates and
normalized PAR2 scores by task, analysis, and primitive.

## Container validation and strategy studies

The [Kissat and Open-WBO study plan](benchmarks/solver-options-plan.md)
specifies the option screen, held-out confirmation, core scaling, and
time budgets. Keep container timings in their own campaign.

The [paper research plan](benchmarks/paper-research-plan.md) defines the
solver panels, questions, comparison cohorts, and evidence required
for a recommendation. Record scoped observations and remaining tests
in the [evidence register](benchmarks/paper-evidence.md).

Use the equivalence checker to compare projected trail sets across
solver backends. For the published fixed-endpoint linear cases, create
a validation capsule from the verified model exports:

```sh
python3 -m scripts.equivalence CAPSULE --prepare STAGED_EXPORT \
  --manifests benchmarks/trail-comparison-01
PYTHONPATH=/path/to/pinned/claasp/src python3 -m scripts.equivalence CAPSULE
```

Use the CLAASP revision recorded in the capsule and install the selected
solvers. The defaults are Chuffed and Z3. Repeat `--backend` to select
other combinations, including `minizinc:SOLVER` for a compatible
MiniZinc solver. Capsule preparation supports `--analysis` and
`--endpoints` to select other staged threshold cases. Additional Boolean
formats can supply a `Backend` adapter to `check_equivalence`.

The check validates each witness and compares projected sets after
every backend reports UNSAT. The checkpoint records equality,
disagreement, or an incomplete search. The command exits with 0 for
agreement, 1 for disagreement with another backend or the reference
answer, and 2 for an incomplete search. These timings include repeated
queries and stay outside the solver performance profiles.

## MaxSAT tools image

Build the Linux AMD64 tools image directly:

```sh
docker buildx build --load --platform linux/amd64 \
  -t claasp-bench-maxsat:mse2026-amd64 docker/maxsat
```

The Dockerfile downloads the MaxSAT Evaluation 2026 archives and
verifies their pinned SHA-256 checksums before unpacking them. To use
local copies, add `--build-context archives=/path/to/archives` to the
same command. The build checks those copies against the same digests.
The image includes UWrMaxSAT, WMaxCDCL, CASHWMaxSAT, and the Open-WBO binary
shipped in the WMaxCDCL archive. The published competition bundles contain
Linux x86-64 executables. Pass `--build-arg BASE_IMAGE=IMAGE` to layer the tools onto an
existing Linux AMD64 CLAASP image. The default standalone image uses the same
Ubuntu base revision as the pinned CLAASP v5 image.

To stage these binaries for the native bare-metal runner:

```sh
mkdir -p suite-v1/solvers/maxsat/bin
container=$(docker create claasp-bench-maxsat:mse2026-amd64)
docker cp "$container:/usr/local/bin/." suite-v1/solvers/maxsat/bin/
docker rm "$container"
```

One-core optimization manifests can select `uwrmaxsat`, `wmaxcdcl`,
`cashwmaxsat`, or `open-wbo`. The harness disables SCIP for UWrMaxSAT and
CASHWMaxSAT and invokes the standalone WMaxCDCL binary. These configurations
differ from the competition entries that enable SCIP. The harness converts
the staged clauses into hard clauses and adds one unit-cost soft clause
per weight bit. It independently checks the returned assignment and
objective against the same LP used by the other backends.

The executable archives and corresponding source are available from the
[MaxSAT Evaluation 2026 artifact](https://zenodo.org/records/21358014).

The dashboard's **CLAASP Version** filter includes the archived GitHub-hosted
v3.2.0 runs and the pinned bare-metal runs. The archived export records the version
and has no source commit, so its revision is shown as **Not recorded**.
The **CLAASP Revision** checkbox under **Columns** only shows or hides the
revision column. Use the filters above the tabs to select results.

### Overnight one-core comparison

The `benchmarks/maxsat-primary/` manifests cover SPECK-05, SPECK-07, and
CRAFT-12. The `benchmarks/maxsat-overnight/` manifests extend the comparison
to ten more case and round-count combinations. Each runs four external
MaxSAT solvers, RC2, and Innovium on the same physical CPU with a 300-second
cap. The comparison uses a different socket from the multicore follow-up
and leaves Gurobi's single-use license available to that campaign.

The overnight campaign completed a first pass before attempting repeats
and reserved a full 300-second budget before starting each trial. The
dashboard's **Source Case** filter finds results for the same staged model
across the original pilot, follow-up, and one-core MaxSAT comparison.

## Replaying archived measurements

The **Reproduce** links in **Full Database** include the pinned case and
single-trial replay command. The [archive guide](benchmarks/archived/README.md)
describes native solver prerequisites and the evidence available for the
legacy CLAASP v3.2.0 Docker runs.

## Comparing results on the dashboard

Open **Guide** for a short introduction to the filters, comparison plots, and
database export.

The full database and its CSV export label unavailable measurements
**Not recorded** and fields that do not apply to a trial **Not applicable**.
The **Peak Memory** column combines the available memory fields and identifies
whether the figure comes from a process, a sampled portfolio, or a legacy
measurement. The original records retain their source fields.

The **Dashboard** supports minimum trail weight, minimum active S-box count,
weight-threshold decisions, and archived trail searches and fixed-weight
enumeration. Each task has two table-free views.

**Case** plots trial timings for one instance and execution setting. Dots mark
completed results, squares mark timeouts at the budget, and a tick marks a
finite trial median. Select a dot to see the outcome and any recorded objective,
bound, or trail count. Optimization uses time to prove optimality with a
verified witness and matching lower bound. Threshold decisions use time to a
verified feasible witness or to solver-reported infeasibility. The archived
CLAASP v3.2.0 views use end-to-end wall time and solver-reported results.
Archived enumeration counts have no independent check of completeness.

**Across cases** plots the weighted share of cases completed within a given
factor of the fastest matched solver. Coverage is the share completed within
the recorded budgets. It determines the displayed leader, with the share
within 2× and then the fastest share breaking ties.

A case requires the same benchmark, CLAASP revision, execution settings,
time cap, and repeat IDs for every solver and version in the panel. Cases
with errors, unverified optimums, or inconsistent conclusive outcomes within
that panel are excluded. Each case uses the trial median, with timeouts
treated as infinite. Cases that time out for every solver stay in the
denominator. The profile gives equal weight to primitive families, then to
primitives within each family, instances within each primitive, and settings
within each instance.

Use the campaign selector and shared filters to narrow the comparison.
The **Solver panel** selector can compare a subset based on recorded
participation when solvers vary across cases. The chart legend only hides or
shows plotted lines. The Dashboard has its own task selector and retains all
outcomes and durations for computing coverage. Archived lowest-weight runs
with SAT status remain available in **Full Database**.

**Full Database** has Default, Timing, and Provenance column presets.
Timing and Case trial details show process peak RSS and sampled portfolio
peak RSS in MiB when the run logged them. GNU time measures the peak RSS
of a process and its threads. The portfolio metric is the largest sampled
sum of resident memory across concurrent workers. It can miss short peaks
and count shared pages in multiple workers. For a one-worker portfolio,
the dashboard uses the measured process peak. Archived memory values
retain their existing source and units in the Legacy memory column.

Revision and version are filters above all three tabs. The checkbox in
Columns controls only whether that field appears in the database table.

Modern results keep the stable `benchmark_id` as the internal join key and
add a structured display name, such as
`extended_speck_32_64_xor_differential_find_minimum_weight_r7b32k64_maxsat_open_wbo`.
The **Tier** is the suite class. `smoke` covers the fast smoke case,
`extended` covers the research suite, and `fixture` denotes synthetic data.
The **Campaign** identifies the procedure and replicate policy. A fast run
within an extended campaign does not change its tier. The run date comes
from the runner start timestamp when available, or an archived completion
timestamp. Legacy names and recorded metadata are retained.

### Solver integration in CLAASP v5

The pinned CLAASP v5 source includes an optional release Docker image and
drivers for selected SAT, SMT, CP, and MILP backends. In a CLAASP v5
environment, `Catalogue().solvers(view="both")` shows the supported drivers
and local availability. An installed executable still needs a compatible
driver to be callable through that API.

The bare-metal timings use staged CLAASP v5 exports and native benchmark
adapters. The four MaxSAT binaries are provided by the benchmark's
separate solver image and are run by this harness alongside RC2. The
harness converts the shared CNF and objective into weighted CNF and
checks the returned witness against the original LP. The MaxSAT entries
do not require a MaxSAT driver in CLAASP. Innovium and Gurobi 11 are
also launched natively for this campaign, using the pinned staged LP.
