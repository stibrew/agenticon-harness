---
name: ask-sid
description: Which skill or flow fits the situation - a router over every skill in this harness (session ritual, porting or changing an ICON component, performance work, debugging, planning, code style) and the phase-boundary decision (continue, subagent, STATE.md handoff, end the session). Use when unsure which skill applies, at the start of a task, at a phase boundary, or when asked "what next" or "which skill".
---

# Ask Sid

A router. Before stating what a skill does or skipping a step, read that
skill's SKILL.md: the lines below orient, they do not decide. `AGENTS.md`
is the authority over every skill.

## Every session: the ritual

1. Start: read `solve.json`, `STATE.md`, `plan.md`, the last `log.md`
   entries, run `tools/bin/icon status`. With `solve.json` `github.issues`,
   the issue is the task and its checklist the definition of done.
   Uncommitted work from an earlier session is committed or explained first
   (`git`, `lab-record`).
2. Work one `plan.md` task at a time; every claim cites a run id or a
   ledger id (`lab-record`; `writing-style` for every line another agent
   reads).
3. End: `[session]` entry in `log.md`, rewrite `STATE.md`, tick `dod.md`,
   `harness session end` (`lab-record`, `git`). Issue work ends in
   `harness pr prepare`; the human pushes.

## Which skill

| Situation | Skills |
|---|---|
| Starting a task, writing `plan.md`, work bigger than a session, implementing a task, grilling a plan, stress-testing a claim | `planning` |
| Writing or changing any code or test; designing a module; naming; reviewing a diff | `programming-style-guide` |
| Reading or changing Fortran | `fortran` |
| Writing or reviewing C++ or CMake | `modern-cpp` |
| `!$ACC`, GPU data movement | `openacc` |
| `!$OMP`, CPU threads, `target` offload | `openmp` |
| `Kokkos::` code, choosing a C++ parallel model | `kokkos` |
| Halo exchange, reductions, decomposition, any `MPI_*` | `mpi` |
| Making anything faster, profiling, `nproma`, layout, a speed claim | `performance` |
| Any ICON build, experiment, run or verify | `icon-workflow` |
| Porting a component (atmosphere, ocean, land) or claiming a port milestone | `port-verification` (the `port` extension) |
| Something fails, differs or regressed; two fixes did not hold | `debugging` |
| Recording results, deferring work, keeping what was learned | `lab-record` |
| Commits | `git` |
| Prose another agent or the human reads | `writing-style` |

## The main flow: port a procedure to verified C++

Needs the `port` extension (`solve.json` `"extensions": ["port"]`).

1. Read the reference exactly: `fortran`, plus `openacc`/`openmp` for the
   directives and `mpi` for exchanges and global sums.
2. Port map entry and savepoints first: `port-verification`. The savepoint
   is the spec and the independent truth for the test.
3. Build it test first: `planning` (implement), `programming-style-guide`,
   `modern-cpp`, and one parallel model chosen once (`openacc`, `openmp` or
   `kokkos`; log the choice as `[decision]`).
4. Prove it: `icon compare` on the savepoints, the component run with
   `icon verify --baseline` (`icon-workflow`), `icon quality`.
5. Review: the self-review checklist, then the `verifier` agent before
   ticking `dod.md`; stress-test claims like "bit-identical" (`planning`).

On-ramps: slow → `performance`, then back to step 4 (a faster run that
fails verification is not faster). Broken or different → `debugging`, down
the `port-verification` ladder to the kernel; differs with rank count:
`mpi`; differs sometimes on GPU: `openacc` (a missing wait).

## Hard stops (no skill routes around them)

`sudo` and `git push` are human-only; builds and runs only through
`tools/bin/icon`; evidence paths are written only by the CLIs; a baseline is
set once from the reference build; tolerances are never loosened to pass.
When the next step needs one of these, it goes under `## Needs human` and
the work continues elsewhere.

## Phase boundaries

Decide what happens next at the end of a chunk of work, never in the middle.
The first yes wins:

1. **Continue?** The next phase needs this one as a primary source and the
   context has room.
2. **A scoped task that needs no steering?** Hand it to a subagent
   (`verifier`, `plan-review`, a review or research question; under
   opencode also `critic` and `explore`). Brief it fully; it knows only the
   prompt.
3. **Is the session's useful life over** (unattended allowance used, a long run started,
   context degrading, task done)? Write `log.md` and `STATE.md` with run
   ids, ledger ids and the exact next command, then end the session.
4. **Otherwise** write `STATE.md` and the `log.md` entries first, then let
   the runtime compact.

Write first, then switch: nothing that matters may live only in the
conversation.
