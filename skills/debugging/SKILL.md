---
name: debugging
description: Finding the cause of a failure and changing course when an approach is not working - errors, build or test failures, crashes, NaNs, runs that differ from the reference, performance regressions. 5-Why root-cause analysis with evidence at every level, then the dead-end reset after two failed attempts. Use when something does not work and the obvious fix did not hold, or when a plan task cannot be completed as written.
---

<!-- Adapted from umputun/cc-thingz plugins/thinking-tools/skills/root-cause-investigator and plugins/workflow/skills/wrong (MIT, commit 99e1c8d); references/ copied alongside. Rewritten for unattended sessions: no clarifying questions to a human who is not there. -->

# debugging

Find the cause before changing anything. A fix for a symptom comes back.

## 1. Gather the facts

Write these down (in your notes or `workspace/tmp/`) before forming a theory:

- What is observed: the error line, the failing check, the numbers.
- Where: run id, build id, file and line, the command that showed it.
- Since when: the last run or commit where it worked (`runs.csv`,
  `git log` here and in the ICON tree). A failure with a known good point is
  a bisection, not a puzzle.
- How to reproduce it with the smallest input: a shorter run, one rank, one
  test, one savepoint.

Useful commands are in `references/techniques.md`; common cause patterns
(configuration, races, resource exhaustion, build and environment) in
`references/patterns.md`.

## 2. Ask why five times

Each level needs evidence, not a guess:

```
Why 1: <immediate cause>          Evidence: <log line, value, file:line>
Why 2: <what produced that>        Evidence: ...
Why 3: <system or configuration>   Evidence: ...
Why 4: <design or process>         Evidence: ...
Why 5: <root cause>                Evidence: ...
```

Stop early when a level is the root (a typo is a typo). Rules:

- Understand before fixing; do not propose a fix until the cause is shown.
- Verify every assumption with data: print the value, read the namelist the
  run actually used (`runs/<id>/namelists/`), diff against the reference.
- Consider several causes; failures in ICON often have two (a namelist
  difference and a missing halo exchange).
- Use version control: when was it introduced, and what changed then?

ICON-specific places to look first: the run log for the first `ABORT`,
`finish` or NaN; `icon verify` output for which check failed and on which
variable; the namelist diff against the reference; the build flags in the
build record (an optimisation-level mismatch explains many "slowdowns");
`msg_level` for more output.

Record the result in `log.md`: `[learned]` with the cause and its evidence,
or `[decision]` if a fix was chosen among several.

## 3. After two failed fixes: reset

The same fix failed twice, or a plan task cannot be done as written. Stop
pushing on the current path:

1. **Restate the problem** in one or two sentences, as `solve.json` or
   `plan.md` states it.
2. **What was tried**, each with its evidence: run ids, build ids, error
   lines, paths. No adjectives.
3. **What is missing**: which fact would decide the next step, and where it
   could come from (a log, `msg_level = 13`, a smaller experiment, a
   reference run).
4. **Alternatives**: two or three, each with how it works, what it costs,
   what it risks, and whether it stays inside `allowed-scope`.
5. **Choose** the one with the best evidence for its cost and say why.
6. **Record** a `[dead-end]` entry in `log.md` with points 1-5; update
   `plan.md`, with a `[deviation]` entry if the plan changes.
7. **If no alternative works without the human**, write the question under
   `## Open questions` or the command under `## Needs human` in `STATE.md`,
   and move to the next task that does not depend on it.

Do not restart the same attempt with cosmetic changes. Do not delete the
evidence of the failed path; the next session needs it.
