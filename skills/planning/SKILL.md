---
name: planning
description: Planning and carrying out work - writing plan.md tasks, charting an effort too big for one session as a map of decisions, implementing a task end to end, stress-testing a plan with the human (grilling), and stress-testing a claim before it is recorded (thesis against antithesis). Use when starting a task, when the work is larger than one session, before implementing a plan item, when the human wants a plan grilled, and before recording a claim such as "this change is safe" or "the speedup is real".
---

<!-- Adapted from mattpocock/skills wayfinder, implement and grilling (MIT) and umputun/cc-thingz dialectic (MIT, commit 99e1c8d). Rewritten for unattended sessions and for both runtimes (Claude Code and opencode). -->

# planning

## Plan a task (`lab_record/plan.md`)

1. Read `solve.json` (goal, definition of done, scope, budget), `STATE.md`
   and the backlog. With `solve.json` `github.issues`, the issues are the
   task and their checklists are the definition of done.
2. Write tasks as `### Task N: <specific name>` with `- [ ]` items. Every
   task ends in a verification item: an `icon verify`, a test, a
   comparison, each with what must hold.
3. Size each task to one session. Larger: chart it (next section).
4. Have the `plan-review` agent review the plan when written and after a
   major change. Under opencode, run it as the `plan-review` subagent.
5. Over-engineering check before you start: does every task serve the
   definition of done? Cut what does not.

## Chart an effort larger than one session

When the way to the goal is not yet visible (the whole port of a component,
a new parallel model), plan decisions, not deliverables.

- **Destination first**: one or two lines saying what is true at the end
  (a spec, a decision, a change). It fixes the scope.
- **The map** is `lab_record/wayfinder/<effort>/map.md`:

  ```markdown
  ## Destination
  <one or two lines>
  ## Notes
  <skills every session should load; standing preferences>
  ## Decisions so far
  - [<ticket title>](issues/NN-slug.md): <one-line answer>
  ## Not yet specified
  <questions you can see coming but cannot phrase sharply yet>
  ## Out of scope
  <ruled out, with why>
  ```

- **Tickets** are `lab_record/wayfinder/<effort>/issues/NN-<slug>.md`, one
  question each, sized to one session, with `Type:` (research, prototype,
  grilling, task), `Status:` (open, claimed, resolved) and `Blocked by:`
  lines at the top. The frontier is the open, unblocked, unclaimed tickets,
  lowest number first.
- **Ticket or fog?** Ticket when you can state the question precisely now,
  even if you cannot answer it yet. Otherwise it stays under Not yet
  specified until an answer makes it sharp.
- **Work the map**: one ticket per session (research tickets may be done in
  parallel). Claim it (`Status: claimed`), resolve it, append `## Answer`,
  set `Status: resolved`, add a one-line gist to Decisions so far, then
  create the tickets the answer made specifiable.
- Research tickets: read docs and the ICON tree; findings go to
  `lab_record/wayfinder/<effort>/research/`. Prototypes go to
  `workspace/tmp/`. Tickets that need the human wait under `## Needs human`
  in `STATE.md`; continue with the others.
- When the way is clear, the decisions become `plan.md` tasks.

## Implement a task

1. State the task and its spec: the `plan.md` item, the ticket, or for a
   port the port map entry and its Fortran procedure.
2. Load the skills the code touches: `programming-style-guide` always; the
   language skill (`fortran`, `modern-cpp`); the parallel model (`mpi`,
   `openacc`, `openmp`, `kokkos`); `performance` for anything speed related.
3. Work test first, in small slices (`programming-style-guide`, Tests).
4. Build often: for ICON only through `tools/bin/icon build`; for a port,
   its own build with warnings as errors. Run single tests often and the
   full suite at the end.
5. Review your diff with the self-review checklist; then `icon quality` (`port` extension) for
   a port, and the `verifier` agent before calling a milestone done.
6. Commit through `tools/bin/harness commit` under the `git` skill. Never
   push.

## Grill a plan with the human

Only when the human is present. Map the plan as a tree of decisions. Each
round, ask every question whose prerequisites are settled, numbered, each
with your recommended answer, worded so "yes" accepts it:

```
Q1 - <title>: <question, with the options>
-> <recommended answer>
```

Find facts yourself (files, tools, logs); put only decisions to the human.
Recompute the open questions after each round; stop when none are left and
the human confirms the shared understanding.

In an unattended session, do not answer your own questions: write them with
your recommended answers under `## Open questions` in `STATE.md`, continue
with work that does not depend on them, and log any default you had to take
as `[decision]`.

## Stress-test a claim before recording it

For claims like "the output is unchanged", "this OpenACC data region is
safe", "the speedup is real":

1. **Thesis**: collect every piece of evidence that the claim is true.
2. **Antithesis**: collect every piece of evidence that it is false: edge
   cases, failure modes, missing checks, a reference that is not the
   reference.
3. Both sides cite file paths with line numbers, run ids with numbers,
   ledger ids.
4. **Synthesis**: weigh both. Where they agree is the strongest signal; name
   what remains unresolved.
5. **Verify** the synthesis against the files and records it cites: does
   the line say that, does the run show that? Revise if not.

Runtime: under Claude Code, run thesis and antithesis as two subagents in
one message so they work in parallel and neither anchors on the other.
Under opencode, give the antithesis to the `critic` subagent and write the
thesis yourself; or, without subagents, write the antithesis first, then
the thesis, then verify.

Record the outcome in `log.md` with its evidence; a claim that survives
only partly is recorded as partly.
