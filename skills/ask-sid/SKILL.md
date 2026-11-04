---
name: ask-sid
description: Ask which skill or flow fits the situation - a router over every skill in this harness (session ritual, the ICON port flow, performance work, planning, reviews, codebase health, vocabulary) and the phase-boundary decision (continue, subagent, STATE.md handoff, end the session). Use when unsure which skill applies, at the start of a task, at a phase boundary, or when the user asks "what next" or "which skill".
---

# Ask Sid

Nobody remembers thirty skills, so ask. Inspired by mattpocock/skills
`ask-matt` (MIT); the flows here are this harness's own.

Before stating what a skill does, or recommending that a step be skipped,
read that skill's SKILL.md: the one-liners below orient, they do not
decide. AGENTS.md is the authority over every skill.

A **flow** is a path through the skills. Most work travels the **main
flow** (port a piece of ICON); three **on-ramps** merge onto it; the rest is
upkeep, vocabulary, or standalone. Underneath all of it runs the **session
ritual**, which no flow skips.

## Always: the session ritual

Every session starts and ends the same way, whatever the flow.

1. Start: the SessionStart hook prints `STATE.md`, the plan, the ledger,
   `icon status`, and, when `solve.json` `github.issues` is set, the
   issue(s) to work on: that issue is the task and its checklist the
   definition of done. Read them. Uncommitted work from an earlier session is
   committed or explained first (`git`, `lab-record`).
2. Work one `plan.md` task at a time; every claim cites a run id or a ledger
   id (`lab-record`, `writing-style` for every line another agent will read).
3. End: `log.md` `[session]` entry, rewrite `STATE.md`, tick `dod.md`,
   `harness session end`, checkpoint commit (`lab-record`, `git`). Work from
   a GitHub issue ends in `tools/bin/harness pr prepare`: a branch with the
   session record whose PR closes the issue; the human pushes it, and the
   task is done when `harness pr status` says merged and closed. Knowledge
   worth keeping goes through `learn`; harness defects through
   `harness feedback add`.

## The main flow: Fortran procedure to verified C++

1. **Read the reference exactly**: `fortran` (kinds, `nproma` blocks,
   `SAVE`, `PRESENT`, intrinsics), plus `openacc`/`openmp` for the
   directives and `mpi` for any `sync_patch_array` or global sum in it.
2. **Place it on the ladder**: `port-verification`. Port map entry first
   (`icon portmap`), then savepoints from the Fortran build. The savepoint
   is the spec and the independent truth for the test.
3. **Build it test-first**: `implement` drives the task, `tdd` one red-green
   slice per procedure, `modern-cpp` and `code-maintainability` for the code,
   and the parallel model chosen once (`openacc`, `openmp` or `kokkos`; log
   the choice as `[decision]`). `codebase-design` only for the port's own
   infrastructure (state, I/O, communication), not to reshape ported physics
   before it is verified.
4. **Prove it**: `icon compare` on the savepoints, then the component run
   with `icon verify --baseline` (`icon-workflow`), `icon quality`.
5. **Review it**: Claude Code's `/code-review` for bugs,
   `spec-standards-review` for spec (the Fortran) and standards, the
   `verifier` agent before ticking anything in `dod.md`. `dialectic` when a
   claim ("bit-identical", "no physics change") needs a counter-proof.
6. **Close**: tick `plan.md`, cite ledger ids, session ritual.

## On-ramps

- **It's slow** → `hpc` first (measure, model, one change per run), then
  `node-performance` for the profile and the roofline, `cache-optimization`
  when the bytes are the problem, `mpi` when the time is in exchanges. The
  result merges back at step 4: a faster run that fails verification is not
  faster.
- **It's broken or differs** → `root-cause-investigator` (5 whys with
  evidence). Differences: go down the `port-verification` ladder to the
  kernel. Differs with rank count: `mpi`. Differs only sometimes on GPU:
  `openacc` (missing `WAIT`). After two failed fixes at the same spot:
  `dead-end`. Fixed: a regression test via `tdd`.
- **Too big for one session** (the whole ocean, a component, the parallel
  model) → `wayfinder`: a map of decision tickets under
  `lab_record/wayfinder/`, resolved one per session. When the way is clear it
  hands off to `plan.md` tasks and the main flow; it does not build.
  `grilling` sharpens a decision with the human present; `plan-review` (the
  agent) checks the resulting plan against `solve.json`.

## Codebase health

- `improve-codebase-architecture` when there is slack: deepening candidates
  in the port or the harness, report in `workspace/tmp/`. A chosen candidate
  becomes a plan task on the main flow.
- `backlog` for anything real that is not being fixed now; `learn` for
  procedures a later session will need.
- `harvest` only in a maintenance session of the boilerplate.

## Vocabulary underneath

- `domain-modeling`: the port's `GLOSSARY.md` and ADRs (ICON terms first).
- `codebase-design`: module, interface, depth, seam, adapter, leverage,
  locality. `tdd`, `improve-codebase-architecture` and
  `spec-standards-review` speak it.
- `code-style` for harness Python and shell; ICON's own conventions inside
  the ICON tree.

## Standalone

- `dialectic`: prove and counter-prove a claim before it is recorded.
- `grilling`: the interview, only with a human present. Alone, write the
  questions and your recommended answers under `## Open questions` in
  `STATE.md` instead.
- `icon-workflow`: any build, experiment, run or verify, even outside a port.

## Hard stops (no skill routes around them)

`sudo` and `git push` are human-only; builds and runs only through
`tools/bin/icon`; evidence paths are written only by the CLIs; a baseline is
set once from the reference build; tolerances are never loosened to pass
(AGENTS.md, `port-verification`). When the next step needs one of these, it
goes under `## Needs human` and the flow continues elsewhere.

## Phase boundaries

A **phase** is a chunk of work: reading the Fortran, the TDD slices, the
verification, a profiling round. Decide what happens next **at** the
boundary, never mid-phase; mid-phase, continue or split the rest into a
subagent. Work the questions in order; the first yes wins.

1. **Can you continue?** The next phase needs this one as a primary source
   (reading the Fortran then porting it is the standard yes), and the window
   has room. Continuing costs nothing and loses nothing.
2. **Is it a tightly scoped task that needs no steering?** Send it to a
   subagent and keep this context clean: a fresh-context `verifier`, a
   review sub-agent, a research question, a sweep with `Explore`. Brief it
   fully; it knows only the prompt.
3. **Is the session's useful life over** (budget, a long run started,
   context degrading, the task done)? Write the handoff the harness already
   has: `log.md` entries with the evidence, `STATE.md` with the next step
   and open questions, then the session ritual. The next session starts
   from those files, not from a summary of this one, so write what it needs
   to act: run ids, ledger ids, the exact next command.
4. **Otherwise** let the runtime compact, after writing `STATE.md` and the
   `log.md` entries first, so nothing that matters lives only in the
   conversation (AGENTS.md: everything that matters is in files).

Every move except continuing turns a primary source into a secondary one.
The harness makes that cheap only if the files are written before the move:
write first, then switch.
