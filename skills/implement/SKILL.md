---
name: implement
description: "Implement a piece of work based on a spec or set of tickets."
---

Implement the work described by the user in the spec or tickets.

If the user passes a ticket reference, fetch it from the issue tracker and state its title before starting. If the reference is ambiguous, ask.

Call the Skill tool with "tdd" where possible, at pre-agreed seams.

Run typechecking regularly, single test files regularly, and the full test suite once at the end.

Once done, call the Skill tool with "spec-standards-review" (and "code-review", the built-in bug review) to review the work.

Commit your work to the current branch.

## In this harness

- The spec or tickets are `lab_record/plan.md` tasks, or wayfinder tickets
  under `lab_record/wayfinder/`; there is no external issue tracker. For a
  port task, the port map entry and its Fortran procedure are the spec.
- Load `tdd` and `code-maintainability`, and `modern-cpp`/`fortran` plus the
  HPC skills the code touches (AGENTS.md, Skills). The hooks enforce the
  language and parallel-model skills.
- "Typechecking" is the build: `cmake --build` of the port's `werror`
  preset; ICON itself builds only through `tools/bin/icon build`.
- Review: Claude Code's `code-review` and the `spec-standards-review`
  skill (the upstream `code-review`, renamed), then `icon quality`, then the
  `verifier` agent before a milestone is called done.
- Commit only through `tools/bin/harness commit` under the `git` skill (the
  port repository or the ICON checkout, never the harness template from a
  task session). Never push.
