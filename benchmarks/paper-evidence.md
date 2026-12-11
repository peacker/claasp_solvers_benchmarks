# Evidence register

This register separates a finished trial set from a finished paper
claim. **Open** means the requisite comparison is missing.
**Partial** means there is verified evidence, with a specific gap
before a recommendation can be closed. **Complete within scope**
means the stated acceptance check has been met for the named cohort
and conditions. Broader claims need their own entry and evidence.
See the [research plan](paper-research-plan.md) for the acceptance
rules and question IDs.

Snapshot checked 11 December 2026. Counts below refer to matched
trials unless stated otherwise. A timeout means the declared task
remained unresolved at the limit.

| ID | Status | Verified observation | Remaining evidence |
|---|---|---|---|
| E01 · Q1–Q3, Q10 | Partial | The first trail-comparison campaign records the tested configurations across fixed and free endpoints, linear and differential cases, and core budgets. It supplies candidate interactions to test. [Trial records](../published-results/bare-metal-trail-comparison-01-v5.jsonl) | Freeze a balanced common-model cohort with SAT, MaxSAT, SMT, CP, CP-SAT, PB and MILP coverage. Replicate across primitives and report uncertainty by case. |
| E02 · Q3, Q10 | Partial | In the 12-case Kissat option screen, the default resolved 34/36 trials, `--sat` 36/36, and the other variants 33/36 each. At Keccak-800, three rounds and weight 22, `--sat` resolved all three seeds and default resolved one. On 12 fresh fixed-endpoint PRESENT, SIMON and Ascon cases, default, `--sat` and `--unsat` each resolved 36/36. All confirmation trials took under 0.26 seconds. [Screen](../published-results/container-solver-options-screen-v5.jsonl) · [Confirmation](../published-results/container-kissat-options-confirmation-v5.jsonl) | The fixed-endpoint confirmation offers little timing discrimination. Confirm on middle-range feasible and infeasible cases from more than one primitive, plus cases with free endpoints. |
| E03 · Q3, Q10 | Partial | The nine-hour Keccak-800 Kissat follow-up completed 39 matched case-and-seed blocks. `--sat` resolved 9/39, default 7/39, and `--unsat` 1/39. At three rounds, `--sat` resolved 3/3 at weight 20 versus 0/3 for default. Default resolved 3/3 at weight 16 versus 2/3 for `--sat`. Every four-round run timed out. SAT witnesses passed the CNF checks. [Follow-up records](../published-results/container-kissat-keccak-options-v5.jsonl) | Replicate the threshold effects with a second frozen cohort and a second solver family. Four-round cases supply coverage limits but yield no timing ranking among the options. |
| E04 · Q1–Q2, Q10 | Partial | In the one-core Open-WBO screen, all settings proved 33/36 optima. In the held-out one-core panel, `-no-lcm` proved 27/36 with either branching setting versus 24/36 for default. On PRESENT-08 differential both variants proved all three optima and default timed out on all three, while on SIMON-11 linear default had the lowest mean runtime. On PRESENT-08 linear the means were about 74–75 seconds with `-no-lcm` and 132 seconds at default. [Screen](../published-results/container-solver-options-screen-v5.jsonl) · [Confirmation](../published-results/container-open-wbo-options-confirmation-v5.jsonl) | Establish whether the benefit transfers beyond the held-out PRESENT cases, across independent primitive families and harder cases. The confirmation does not distinguish the two branching settings clearly. |
| E05 · Q10 | Partial | Both 32-worker panels finished and their winner logs were replayed against the staged clauses and objectives. Open-WBO proved 15/24 optima using `-no-lcm -rnd-freq=0` versus 12/24 at default. The three extra optima came from PRESENT-08 differential. Kissat default and `--sat` each completed 24/24 fast cases. [Frozen portfolio protocol](https://github.com/peacker/claasp_solvers_benchmarks/pull/18) | Compare the same policies and cases at 1, 4, 8 and 32 cores under matched environments and budgets. Add harder inputs for Kissat. The raw portfolio checkpoints are archived locally. |
| E06 · Q5 | Complete within scope | Chuffed and Z3 completed projected enumeration with identical sets on six fixed-endpoint linear threshold models of Ascon, PRESENT and SIMON. The cases contain 0, 1, 0, 9, 0 and 1 projected trails respectively in the checked order. [Check and protocol](https://github.com/peacker/claasp_solvers_benchmarks/pull/15) | This completes the six-case translation check. Enumeration rankings require larger output sizes, more eligible solvers, and separately verified exhaustion. |
| E07 · Q10 | Complete within scope | Three controlled solo-versus-concurrent repeats per container passed under the observed background load. The largest paired timing changes were 2.8% on the Kissat server and 3.8% on the Open-WBO server. [Qualification protocol](https://github.com/peacker/claasp_solvers_benchmarks/pull/18) | Repeat qualification if topology, workload, or placement changes. This check supports the published placement protocol for these jobs. |
| E08 · Q8–Q9 | Open | Truncated-differential pilot data and SPECK boomerang and differential-linear work provide candidate benchmark sources. [Pilot records](../published-results/bare-metal-pilot-v5.jsonl) | Inventory the exact quadratic and linear exports, verify projected equivalence and objective preservation, pin the final model signatures, and run the matched comparison. Define separate semantics and reference checks for division property, integrals and quasi-differential tasks. |
| E09 · Q4, Q6–Q7 | Open | The task definitions and outcome measures are documented in the research plan. | Prepare exact reference instances for completion, counting, hull evaluation and endpoint impossibility. Add independent verifiers and measure supported paradigms on each task. |

For each new entry record the cohort and task, solver builds and
options, model identity, verification level, outcome and budget,
link to the reproducible records, and the next test that could
change the conclusion. Keep the earlier observation when adding a
new cohort, so changes in scope remain visible.

## Balanced minimum-weight pilot

**E10 · Q1 · Partial.** The first balanced cohort is running on six
calibrated free-endpoint cases. Kissat, Open-WBO, Z3, Chuffed, CP-SAT,
SCIP, and RoundingSat each reached the known optimum of 4 on the
common fixed-endpoint Ascon control on both servers. Timed results
are checkpointed after clause and objective replay and a comparison
with the frozen reference. This closes the launch control check.
Complete the 42 timed trials and select a disjoint cohort before
using the campaign to support a paper recommendation.
[Protocol and cases](paper-balanced-01.md)
