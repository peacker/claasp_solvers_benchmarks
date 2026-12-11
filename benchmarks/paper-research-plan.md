# Choosing a solver for symmetric cryptanalysis

The paper will give a conditional recommendation for a specified task,
analysis, primitive class, resource budget, and level of evidence. Each
recommendation names the paradigm and, where the evidence supports it,
a solver version, formulation, and configuration. The
[evidence register](paper-evidence.md) records narrower observations
as they become available.

## Solver panels

| Panel | Initial routes | Question it adds |
|---|---|---|
| SAT | Kissat and CaDiCaL. Add a native XOR-aware SAT route where the relation exposes parity. | How well do clausal engines decide, enumerate, and prove bounds? For optimization, include the entire incremental or bounded-search policy. |
| MaxSAT | Open-WBO and RC2 as anchors. Screen the already staged UWrMaxSAT, CASHWMaxSAT, and WMaxCDCL versions. | When does weighted optimization beat a sequence of SAT decisions? |
| Pseudo-Boolean (PB) | Pilot RoundingSat on exact Boolean inequalities and objectives. | Does retaining cardinalities and weighted sums help relative to CNF, MaxSAT, and MILP? Where possible, check PB certificates. |
| SMT and OMT | Z3 and cvc5 where supported. Compare Boolean and native bit-vector SMT translations for ARX. Include optimization modulo theories where the backend and objective support it. | Does native arithmetic or propagation change the result relative to bit-blasting or repeated decisions? |
| CP and CP-SAT | Chuffed and an independently selected propagation-based CP engine such as Gecode. Include OR-Tools CP-SAT as a hybrid. | Do native table constraints, propagation, or lazy clause generation help on specific structures or tasks? |
| MILP | Gurobi and SCIP, with the Innovium build identified separately from the other entries. | When do linear relaxations and bounds improve proof time, coverage, or memory use? |
| MIQCP | The staged Gurobi route and an eligible SCIP route after verifying reader and global bound behavior. Run exact MILP counterparts on the same cases. | Does keeping quadratic constraints improve solving, memory, or bound quality? Record the backend's effective reformulation when observable. |
| Counting and knowledge compilation | Projected model counting and a weighted counting or compilation route where the weights are represented exactly. | When is obtaining a count or aggregate cheaper than materializing every trail? |
| Specialized exact search | A Matsui-style branch-and-bound or dynamic-programming baseline for supported trail problems. | When does structure-specific search outperform general-purpose backends? |

The first cross-paradigm panel covers SAT, MaxSAT, SMT, CP, CP-SAT, and
MILP. Add PB early. MIQCP, specialized search, and counting enter the
tasks they support. Keep solver family, input formalism, implementation,
and search strategy as distinct metadata fields. A release can report
hybrid implementations and name the pipeline that actually ran.

Primary references for the added routes include [certified PB
optimization](https://drops.dagstuhl.de/storage/00lipics/lipics-vol340-cp2025/html/LIPIcs.CP.2025.21/LIPIcs.CP.2025.21.html),
[MiniZinc backend technologies](https://docs.minizinc.dev/en/stable/solvers.html),
[Gurobi 11's quadratic model controls](https://docs.gurobi.com/_/downloads/optimizer/en/11.0/pdf/),
[projected counting](https://arxiv.org/abs/1507.07648),
[weighted counting and compilation](https://proceedings.kr.org/2023/40/),
and [specialized branch-and-bound for differential and linear
trails](https://academic.oup.com/comjnl/article-abstract/64/4/610/5880463).

## Questions and testable hypotheses

For every applicable row, ask which paradigm has the strongest held-out
result, which solver and reproducible configuration to select within
that paradigm, and whether the recommendation changes across the
dimensions below.

| ID | Task or comparison | Conjecture to test | Required measure |
|---|---|---|---|
| Q1 | Find the minimum-weight trail for a fixed number of rounds, with free endpoints | Optimization-aware backends may pay off later in the search than SAT or SMT. | Time to a first verified trail, time to a verified optimum, and incumbent and bound at timeout. |
| Q2 | Find the minimum with one or both endpoints fixed | Endpoint restrictions may change the ranking relative to Q1, even at the same round count. | Identical measures and matched free and fixed instances with reported endpoint selection. |
| Q3 | Find any trail below a weight bound or prove none exists | SAT or SMT may lead on positive decisions. Proof-oriented strategies may change the ordering below the minimum. | Separate positive and negative decisions at nearby thresholds on the same relation. |
| Q4 | Verify a complete trail or complete a partial trail | Direct component replay may dominate complete verification. The solver ranking for completion may depend on which variables are fixed. | Verification time and validity for complete trails. Time to a completion or a rejection for partial trails. |
| Q5 | Enumerate all trails at a fixed weight or under a threshold, with specified endpoints | The best first-answer engine may lose when blocking and emitting many projected solutions. | Time to first result, output curve, unique projected trails, peak RSS, and time to prove exhaustion. |
| Q6 | Count trails, or evaluate a fixed-endpoint hull or aggregate | Exact counting or compilation may beat enumeration when the desired output is an aggregate. | Exact projected count or signed/weighted value, compilation or preprocessing cost, and evaluation time. Keep approximate estimates in a separate experiment. |
| Q7 | Prove an endpoint relation impossible, or discover an endpoint pair with that property | Search and proof may benefit from different models and solvers. | Time to a validated proof for the fixed pair, and end-to-end search time for discovery. |
| Q8 | Minimize active components or prove a division-property or integral bound | Compact inequalities or native constraints may help on coarse models even when exact trail searches favor another route. | Verified activity bound or property-specific certificate, with the exactness and domain of the model stated. |
| Q9 | Solve equivalent native MIQCP and linearized models for boomerang and differential-linear tasks | Preserving quadratic structure may help for some middle-layer models. | Equivalent projected feasible sets and objective, proof time and coverage, memory, and final gap. |
| Q10 | Change solver version, options, encoding, and cores | Improvements can be specific to a threshold, primitive, model or hardware budget. | Matched baseline and candidate results by case, held-out validation, wall time, CPU time, peak RSS and worker strategy. |

A negative weight-threshold decision differs from proving a
cryptographic endpoint event impossible. A minimum-weight
characteristic differs from a hull sum. For differential-linear and
boomerang models, define the transition semantics, any decomposition
assumptions, what the objective represents, and the verification
available. For quasi-differential models, specify the event or
relation, weight or score, and reference checker before assigning
cases. Give rotational-XOR, truncated differential, division property
and integral cases their own semantic labels.

## Dimensions and cohorts

- **Analysis.** Start with XOR differential and linear. Expand in
  stages to truncated differential, impossible differential,
  division property and integral, boomerang, differential-linear,
  rotational-XOR, and quasi-differential. Include variant-specific
  definitions and an equivalence check before timing.
- **Structure.** Cross the nonlinear operation and the construction.
  Start with S-box SPNs such as PRESENT and AES, word-oriented
  activity models such as CRAFT and Midori, S-box Feistel such as DES,
  ARX such as SPECK, AND-RX Feistel such as SIMON, and permutations such
  as Ascon and Keccak-800. Include more than one primitive for a
  family-level claim where feasible. Record block, state, key and
  tweak sizes, rounds, and the key model.
- **Restrictions.** Record endpoint selection, full or partial
  fixation, nonzero conditions, threshold position relative to a
  known minimum, and output cardinality. Include both satisfiable and
  infeasible decisions. Predeclare seeds and do not select endpoints
  by a finalist's timing.
- **Difficulty.** On a disjoint calibration cohort use fixed
  reference settings and a 300-second cutoff. Provisional strata are
  below 10 seconds, 10–120 seconds, above 120 seconds with a conclusive
  result, and right-censored at the cutoff. Freeze the estimator,
  reference panel, and assignment rules before scoring the final
  cohort. Keep near-instant checks for correctness, and focus runtime
  comparisons on the middle and informative hard cases.
- **Resources.** Cross 1, 4, 8, and 32 cores where supported. Record
  platform, memory, affinity, solver threads, portfolio strategy,
  compile or flatten times, and warm-start policy. Compare under
  equal caps on the same platform and report licensing or unavailable
  configurations as missing coverage.

Grow the study in stages. Use a balanced core panel across the
ordinary trail-analysis strata, then add focused panels where the
semantics or eligible solvers change. Predeclare which family-level
interactions are primary. Treat sparsely sampled combinations as
exploratory and record gaps in the register.

## Evidence needed for a paper claim

1. **Freeze the protocol and case identity.** Record the revision,
   semantics, projection, objective, solver build, model and input
   hashes, fixed conditions, resource cap, and optional native
   preprocessing. Use equal tuning budgets within a comparison, then
   select configurations on calibration and score on a held-out
   cohort. A held-out tuning claim needs an independent split by
   primitive or endpoint family as appropriate.
2. **Establish model equivalence.** Check projected feasible trails
   and objective values against the reference relation. Use
   construction proofs or certified transformations where available,
   exhaustive small-instance checks, and independent witness replay
   on timed cases. Record exactly which bounded checks were done.
   For bounds and negative claims keep checked certificates or
   independently reproduced reference answers, and label reported
   solver bounds when no independent verification exists.
3. **Measure the whole task and the search phase.** For the common
   relation panel, publish build and solve components. For the
   end-to-end panel, give each paradigm a predeclared idiomatic exact
   model. Count all optimization and enumeration calls, including
   bound tightening and exhaustion, and distinguish wall time,
   CPU-seconds, and sampled portfolio RSS.
4. **Compare on matched cohorts.** Report conclusive coverage first,
   timeout-aware performance profiles, and paired speed ratios where
   both runs finish. For aggregate estimates use the primitive or
   case as the independent unit, with repeated seeds nested within
   cases. Show uncertainty and sensitivity to case weighting,
   cutoff, and leaving out a primitive. Equal coverage with
   practically small times yields a tie or an unresolved rank.
   [Performance profiles](https://arxiv.org/abs/cs/0102001)
5. **Close only the specified claim.** Require the frozen target
   coverage, verified results, held-out replication and an uncertainty
   statement for the named population. Mark a result partial when
   these conditions are missing, even if every timed trial has
   finished. For a practical solver recommendation, give the best
   tested setting and the conditions under which other settings win.

Existing comparisons of differential-search formalisms provide useful
related work. The hypotheses above will be evaluated on our frozen
cohorts and equivalent task definitions. [Primary comparison study](https://eprint.iacr.org/2024/105)
