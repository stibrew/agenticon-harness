---
name: dead-end
description: Reset when the current approach is not working - restate the problem, list what was tried with evidence, propose alternatives, choose one, record the change of course. Use after two failed attempts at the same fix, or when a plan task cannot be completed as written.
---

<!-- Adapted from umputun/cc-thingz plugins/workflow/skills/wrong (MIT, commit 99e1c8d), for unattended sessions: no clarifying questions to a human who is not there. -->

# dead-end

Stop pushing on the current path. Step back and re-examine from the start.

1. **Restate the problem** in one or two plain sentences: what must be true
   when it is solved, as `solve.json` or `plan.md` states it.
2. **What was tried**, each with its evidence: run ids, build ids, error
   lines, file paths. No adjectives.
3. **What is missing**: which fact, if known, would decide the next step, and
   where it could come from (a log, a dump with `msg_level = 13`, a smaller
   experiment, a reference run).
4. **Alternatives**: two or three, each with how it works, what it costs, what
   it risks, and whether it stays inside `allowed-scope`.
5. **Choose** the one with the best evidence-to-cost ratio and say why.
6. **Record**: a `[dead-end]` entry in `lab_record/log.md` with points 1-5
   condensed; update `plan.md`, with a `[deviation]` entry if the plan
   changes.
7. **No alternative without the human**: write the question under
   `## Open questions` or the command under `## Needs human` in `STATE.md`,
   and move to the next task that does not depend on it.

Do not restart the same attempt with cosmetic changes. Do not delete evidence
of the failed path; the next session needs it.
