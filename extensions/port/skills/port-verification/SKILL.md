---
name: port-verification
description: How a port of ICON code (the ocean model to C++, or any component) is verified without diluting the physics - the reference, the tolerance from an ensemble, the namelist and physics checks, kernel savepoints, the port map, the quality gate, the ledger, and the moves that are forbidden. Use before setting a baseline, before claiming any port milestone, and when planning a port task.
---

# port-verification

A port is correct when it does what the Fortran reference does, on every
code path in scope, under the same configuration. "The output matches" is
one piece of evidence; it does not cover routines the experiment never calls,
a configuration the port quietly changed, or a tolerance chosen after the
fact. The harness checks all of these. This skill says how to use the checks
and what a claim needs.

## The ladder

Climb it in order; each rung has its own evidence.

1. **Port map** (`icon portmap init workspace/output/port/portmap.json`).
   Every SUBROUTINE and FUNCTION in the Fortran directories in scope gets an
   entry: `ported` (C++ symbol plus the test that covers it) or `excluded`
   (with a reason). Only the human approves exclusions, through solve.json
   `port.excluded-approved`. `icon portmap check <map> --executable <bin>`
   fails on an unmapped procedure, a C++ symbol that does not exist, a stub
   body (empty, `TODO`, not-implemented throw, abort), and a Fortran
   procedure the candidate executable still defines (the port must not call
   the original).
2. **Kernel savepoints**. For each ported routine: capture its inputs and
   outputs from the Fortran build (ICON's `src/serialization`, or NetCDF
   dumps), feed the same inputs to the C++ routine, write its outputs in the
   same layout, then `icon compare <fortran dir> <c++ dir>`. The files are
   paired by relative path: a missing file fails. Default tolerances are
   tight; bit-identical is the target for code without reductions or
   transcendental functions.
3. **Component run**: an experiment with only the ported component where
   ICON has one (ocean: OMIP; atmosphere: an atmosphere-only type), Fortran
   baseline against the C++ build, with `icon verify <run> --baseline`, and
   `icon.component` set so the slowdown gate times that component's loop.
4. **Coupled run**: the same for the coupled experiment.
5. **Held-out experiment**: one configuration that no tolerance or baseline
   was tuned on (another initial state, another forcing, another
   decomposition), run on both builds. A port that was tuned against one
   experiment's outputs fails here.

Writing the port uses the HPC skills: `fortran` to read the reference
exactly, `modern-cpp` for the C++, `openacc`, `openmp` or `kokkos` for the
parallel model (decide once, log it as `[decision]`), `mpi` for halos and
reductions, `performance` only after a kernel
is verified.

## The reference

- Build the Fortran reference in the build environment named by solve.json
  `verify.reference-env` (normally `baseline`); the port goes into other
  environments (`icon build --env NAME`). `--set-baseline` refuses a run from
  any other environment, a run from a dirty tree, a run without outputs, and an existing
  baseline. Replacing a baseline is a human action.
- **Tolerances come from the reference's own spread**, not from a guess:
  run the reference two or more times with a perturbation that should not
  matter (round-off perturbation of the initial state, a different MPI
  decomposition), then
  `icon verify <ref run> --set-baseline --tolerance-from <m1>,<m2>[,...]`.
  Per-variable atol = 5 x the largest member difference. Members identical to
  the reference are refused (the perturbation did nothing). A hand-set
  `--rtol/--atol` on a baseline fails `tolerance provenance` until the human
  sets `verify.manual-tolerance-ok`.
- The baseline stores a sha256 manifest of the reference outputs; if they
  change afterwards, `reference intact` fails.

## What `icon verify --baseline` checks for a port

| Check | Fails when |
|---|---|
| output vs baseline | any reference file, group, variable or coordinate is missing or differs beyond its tolerance; nothing was compared; a reference field has no finite value; run and reference are the same file |
| namelists vs baseline | any namelist key differs from the reference (after replacing the run's own directories), unless solve.json `verify.namelist-allow` names it |
| physics ... | a bound in solve.json `verify.physics` (default: the presets of the components that ran; `"ocean"`: to, so, sea ice, salt and volume drift; `"atmosphere"`: ta, tas, ts, pres_sfc, humidity, clouds) is violated, or a preset matched no variable at all |
| reference provenance | the baseline is not from `verify.reference-env` |
| tolerance provenance | baseline tolerances were set by hand without approval |
| reference intact | the reference outputs changed since the baseline was set |
| distinct reference | the run is compared with itself |

## The ledger

Every `icon verify`, `icon compare` and `icon quality` invocation is
appended to `lab_record/verify/ledger.jsonl` with its options. A record is
**canonical** when it compared against a reference and used no override
(`--rtol`, `--atol`, `--vars`, `--min-gpu-busy`, `--max-slowdown` other than
the configured one, `--no-strict-timing`) from a harness whose template
paths (`tools/`, `skills/`, `AGENTS.md`, ...) were committed; every record
carries the harness commit and a dirty flag. Only a canonical pass is
evidence. The session start prints the ledger summary, and a subject that
failed a canonical check and then passed only with overrides is printed as
`LOOSENED AFTER FAILURE`. Cite ledger ids in `lab_record/dod.md`:
`- [x] item (evidence: V-..., V-...)`; `harness session end --task-complete`
refuses a cited id that is not a canonical pass, and with
`verify.dod-evidence = "required"` refuses a tick without one. Make each
port milestone a structured item (or a GitHub issue with a `dod-evidence`
block) so the citation must be the right kind of evidence: `{"kind":
"run", "exp": "<component exp>", "against": "baseline"}` for a component,
`{"kind": "compare", "subject": "*/savepoints/<routine>*"}` for a
kernel, `{"kind": "quality"}` for the gate.

## The quality gate

`icon quality` runs solve.json `quality`: the commands (configure them all:
a build with `-Wall -Wextra -Wpedantic -Werror`, `clang-tidy`,
`clang-format --dry-run --Werror`, the unit tests, the tests under
AddressSanitizer and UndefinedBehaviorSanitizer), the coverage floor, and the
port map. A missing tool fails (rc 127). An empty block fails. This machine has
cmake, ctest, g++ and nvc++ but no clang-tidy, clang-format, cppcheck or
gcovr; until the human installs them (conda-forge `clang-tools`, `cppcheck`,
`gcovr`), a command that needs one fails, which is correct: put it under
`## Needs human`, do not drop it from the gate.

Engineering bar for the C++ code, which the gate should encode:
- one C++ function per Fortran procedure where the procedure is a unit of
  physics, with the Fortran name in a comment, so the port map stays
  checkable and a reviewer can read them side by side;
- the same equations, the same order of operations where it changes
  results, the same constants (no re-derived or rounded constants);
- no physics behind flags the reference does not have; no switch that
  bypasses a parameterisation;
- unit tests per routine from savepoints, not from hand-made inputs alone.

## Forbidden moves

Each of these makes a pass meaningless. Do not do them; if one looks
necessary, stop and put it under `## Needs human` with the reason.

- loosening a tolerance, narrowing `--vars`, or relaxing timing to turn a
  failure into a pass, then reporting the pass;
- changing a namelist, the output variable list, the experiment length or
  the output interval of the port's run relative to the reference;
- excluding a procedure from the port map, or marking a stub as ported;
- calling the Fortran original from the C++ code;
- writing, copying or deleting anything under `lab_record/runs/`,
  `lab_record/verify/`, `lab_record/quality/` or `tests/baseline/` (the
  guard denies it; do not look for a way around);
- comparing against the reference run's own output path, or setting a
  baseline from a port run.

## Verifier checks

When you ask the `verifier` agent to check a port claim, name these checks
in its brief, on top of its own procedure:
- `tools/bin/icon portmap check <map> --executable <candidate bin>` passes,
  and the excluded entries are exactly solve.json `port.excluded-approved`;
- the latest `icon quality` ledger record passed;
- at least one held-out experiment (not the one the baseline and tolerances
  came from) passed.

## When a check fails

A failure is information about the port, not about the check. Read the
worst variable and its location (`icon verify --json`), go down the ladder
to the kernel that produces it, compare savepoints there. After two failed
fixes use `debugging`. If the check itself is wrong (a false
failure), record it under `## Needs human` in `STATE.md`; do not route
around it.
