# First balanced paper pilot

Run minimum-weight optimization with free endpoints on three linear and
three differential cases. The calibration timings are from earlier
one-core trials. Every case had at least one conclusive reference
run in the 10–120 second range. This reused calibration cohort
measures coverage and calibrates the larger held-out study.

- Linear cases are PRESENT-80 at seven rounds, SIMON-32/64 at ten
  rounds, and Ascon at two rounds.
- Differential cases are PRESENT-80 at seven rounds, SIMON-32/64 at
  ten rounds, and SPECK-32/64 at seven rounds.

Every case runs the same seven routes on the same host and CPU.
Kissat uses an unbounded feasible query followed by bounded binary
search over the integer weights. Open-WBO reads weighted CNF, Z3
reads Boolean SMT-LIB with an exact integer objective, Chuffed and
CP-SAT read the same MiniZinc model, SCIP reads LP, and RoundingSat
reads OPB with its SoPlex integration disabled. All routes use the
pinned CLAASP v5 relation and objective specified in the manifest.
The LP and MiniZinc inputs come from the prior verified export.
The other representations use the same canonical clauses and weight bits.

Use one trial per case and solver, one pinned physical core and a
300-second cap. There are 21 scored trials on each server, with a
105-minute solver-time ceiling per server. Each of seven solvers must
first solve the same fixed-endpoint control to its known optimum.
The benchmark records case, status, wall time, incumbent, bound,
input hash, affinity and peak RSS. It records first-witness timing
where the backend exposes it. The runtime includes solver-specific
input processing and all SAT bound queries. Check every incumbent
against the original clauses and objective and cross-check reported
optima against the frozen reference. Publish solver-reported bounds
with their verification scope.

The two panels are recorded in the [slot 1 manifest](paper-balanced-01/slot-1/campaign.json)
and [slot 3 manifest](paper-balanced-01/slot-3/campaign.json). The archive contains
25 of 42 planned trials. Slot 3 completed all 21. Slot 1 stopped after four
records when a witness failed hard-clause verification. The
[coverage report](../results/evidence/paper-balanced-01/coverage.json) lists the
17 unrecorded slots and both sets of controls.

Run a manifest through the shared campaign runner on Linux x86-64 with
the pinned CLAASP checkout, matching solver executables, GNU time named
`gnu-time`, and an available PySCIPOpt installation. Put the MiniZinc
2.9.4 driver in the binary directory as `minizinc` with Chuffed and CP-SAT
registered. The runner verifies the MiniZinc backend versions. The archived
trials identify those backend versions rather than their executable hashes.

```sh
python3 -u scripts/run_campaign.py run MANIFEST --server private-epyc --cpu 20 \
  --claasp-source CLAASP_CHECKOUT --bin-dir BIN_DIR --output OUTPUT
```

See the [case manifests](paper-balanced-01) and [paper evidence register](paper-evidence.md).

The solver builds are Kissat 4.0.4, Open-WBO from the MaxSAT Evaluation
2026 archive, Z3 4.15.4, Chuffed 0.13.2, OR-Tools CP-SAT 9.14.6206,
SCIP 9.2.1 via PySCIPOpt 5.5.0, and RoundingSat commit
`d4edbf7908a9bb951fd181940919e0f3ac7ab1ee`.
MiniZinc 2.9.4 drives Chuffed and CP-SAT with matching driver and
backend executable hashes on both hosts.
