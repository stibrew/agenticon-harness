---
name: icon-workflow
description: The build, experiment, run, verify sequence for ICON on this machine through the harness CLIs, how to read the results, and the traps already known. Use for any ICON build, run or measurement.
---

# icon-workflow

All paths come from `solve.json` `icon`: `source-dir` (an existing checkout,
never cloned), `branch`, `build-dir`, `env`, `machine`, `experiment` (a
config name under `tools/build_and_run_icon/experiments`, such as `cpl_r2b4`,
or a path to a mkexp config).

`icon.machine` names a profile in `tools/build_and_run_icon/machines/`
(`gb10`, `generic`): its configure wrapper, build kinds and mkexp
environment. Experiment ids are `<config>_<machine>`, so results and
baselines stay per machine.

`build-dir` holds named build environments, each with its own builds, venv
and experiments; `icon.env` (default `baseline`) is the one in use.
`icon build --env NAME` builds into another (created if absent);
`icon experiment` and `icon run` take `--env NAME` too. `icon status` lists
them. Rule: a source change you want to compare gets its own environment,
so the reference binaries survive; a rebuild of the same source reuses it.

## Sequence

1. `tools/bin/icon status`: is the lock free, is something running, what
   were the last runs and builds.
2. `tools/bin/icon build [all|source|gpu|cpu|venv|yac|hiopy]` wraps
   `build-icon.sh` with the machine profile. `all` builds every kind the
   profile lists (gb10: gpu and cpu, which a hybrid run needs both of;
   generic: cpu) plus the venv, YAC and hiopy (10-60 minutes). Options: `--jobs`, `--unified-mem`,
   `--gpu-target`, `--skip-hiopy`, `--skip-source`. The build is detached by
   default (it outlives the session); poll with `icon status`. Use `--wait` to
   block in the foreground.
3. `tools/bin/icon experiment [config] [KEY=VALUE ...]` generates the mkexp
   run scripts under `<build-dir>/<EXP_ID>/scripts/`, with executable, venv
   and launcher paths rewritten to this build, as `<config>_<machine>`.
   `FINAL_DATE=...` style overrides pass straight to mkexp; on generic, `CPUS=N`
   sets the rank count. On a machine with a GPU build, an experiment
   without an atmosphere is generated with `--build cpu`.
4. `tools/bin/icon run <EXP_ID> --change "<what differs>" [--previous RUN]
   [--pre]` launches detached and prints the run id. `--pre` runs the hiopy
   `pre --destructive` job first (required after output variable changes).
   `--wait` blocks instead. The run records other users' CPU load, and the
   GPU's when the executable is a GPU build. Its commit is that of the
   executable (the build stamp), not of the checkout.
5. `tools/bin/icon status` until the run has finished, then
   `tools/bin/icon verify <RUN> [--baseline | --ref RUN]`. Comparing against
   a reference is a speed claim: the run fails if it is slower than the
   reference beyond `verify.max-slowdown-pct` (default 3, `--max-slowdown`),
   and `timing comparable` must pass -- it fails when the build mixes
   optimisation levels across languages (a Fortran-vs-C++ timing then
   measures the compiler too), when the reference was built with other flags,
   or when other load ran during either run. `--no-strict-timing` relaxes the
   timing warnings; without a reference there is nothing to compare and they
   stay warnings.
6. Record: a `[run]` entry in `log.md` with the verify summary, and
   `STATE.md`. Tick the item in `lab_record/dod.md` when its evidence lands.

## Skills for the work around a run

Changing Fortran: `fortran` (and `openacc`/`openmp` for directive code).
Measuring or improving speed: `performance`, and
`performance` for layout or `nproma` changes. Rank counts, halos and
reductions: `mpi`. The hooks deny edits and profiler commands until the
matching skill is active (AGENTS.md, Skills).

## Before a run that changes ICON source

Commit in the ICON tree first (`harness commit --repo icon`) on the branch
`solve.json` `icon.branch` names (used as-is, defaults to `name`), then rebuild
the affected build (`icon build gpu` or `cpu`). `icon build` and `icon run`
record the commit and whether the tree was dirty.

## Reading results

- `lab_record/runs/<id>/summary.json`: status, timers, SDPD, GPU statistics,
  output path, completion markers.
- `components` lists what ran (from the namelists). `sdpd_total` = simulated
  seconds / `timer_total_s` (the longest report); `sdpd_loop` uses the time
  loop of `loop_component` (`icon.component`, else the atmosphere's
  `integrate_nh`, else the only component). Compare with `previous_run`
  only for the same experiment, length and machine.
- `gpu_busy_frac` far below the baseline means a GPU build ran on the host:
  a failure that reports success. `icon verify` flags it.
- `source_dirty=yes` disqualifies a run as evidence.

## Baseline

`icon verify <RUN> --set-baseline` stores a checked run as
`tests/baseline/<EXP_ID>.json` (metrics, every output file with its sha256,
namelists, tolerances, the build it came from). `--baseline` compares
against it. It is set once: an existing baseline is never replaced by the
CLI, and the guard denies any other write under `tests/baseline/`. Derive
tolerances from perturbed reference runs with `--tolerance-from R1,R2`
rather than `--rtol/--atol`. For a port, follow the `port-verification`
skill.

Every `icon verify` is recorded in `lab_record/verify/ledger.jsonl`. Cite
the ledger id of a canonical pass (no `--rtol/--atol/--vars/
--no-strict-timing`) in the `[run]` entry; a non-canonical pass is not a
result.

## Traps (from tools/build_and_run_icon/machines/*/README.md)

- One job at a time per machine. Builds and runs share the lock.
- A lock held by a process that is alive but hung (a stalled runner) is
  reclaimed after its heartbeat goes quiet for 900 s; a foreground job killed
  by a signal or past `run.timeout-s` / `build.timeout-s` releases the lock
  itself. `harness session reconcile` clears a lock and closes a session left
  by a stall; `icon status` shows it.
- gb10: the build uses half the cores; all 20 can push the box into swap.
- `INTERVAL` below 2.5 hours aborts in `atm_crosscheck` with
  `divdamp_order = 24`; use 3-hour chunks.
- hiopy variable lists must name registered variables; the run aborts on one
  variable per attempt. `msg_level = 13` dumps the registry at the start of
  the time loop.
- A 64 MB `/dev/shm` in a container breaks MPI shared memory (gb10: a
  segfault in `MPI_Init`); both mkexp environments work around it.
- More ranks than cores is a slow success, not an error; the template refuses
  it. Do not override that.
- `cuobjdump --list-elf <gpu build>/bin/icon` shows whether device code is
  there; `nvidia-smi` during the run shows whether it is used.
