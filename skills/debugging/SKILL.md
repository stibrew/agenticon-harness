---
name: debugging
description: Finding the cause of a failure and changing course when an approach is not working - errors, build or test failures, crashes, NaNs, runs that differ from the reference, performance regressions. Kepner-Tregoe is/is-not, bisection from the last good state and 5-Why root-cause analysis with evidence at every level; what happens when the harness detects a loop. Use when something does not work and the obvious fix did not hold, or when a plan task cannot be completed as written.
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
- Is / is not (Kepner-Tregoe problem analysis): which variable, file,
  component, rank count, machine and time step show it, and which
  comparable ones do not. The cause must explain both columns.
- Does the same executable give the same result twice? If not, it is
  machine noise (other load during the run) or a race or uninitialised
  memory in the code; settle which before changing anything else.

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

## 3. When the path is not converging

The same fix failed twice, or a plan task cannot be done as written: stop
changing things and go back to steps 1 and 2 with the new evidence. Record
the abandoned path as `[dead-end]` in `log.md`; if the plan changes, log a
`[deviation]`; a question only the human can answer goes under `## Open
questions` or `## Needs human` in `STATE.md`, and you move to work that
does not depend on it.

If you do not, the harness does it for you (`AGENTS.md`, Work). At the
third attempt in a row that ends the same way, `icon build` and `icon run`
of that experiment refuse until a root-cause review from a fresh context is
filed. You cannot write that review yourself:

- `tools/bin/harness drift review <loop>` runs the reviewer in a separate
  process and files its answer (`icon verify` does this itself when a
  review command is available).
- Under Claude Code otherwise: `tools/bin/harness drift show <loop>` writes
  the brief and prints one prompt; call the `dead-end-review` subagent with
  exactly that prompt, no theory added; then `tools/bin/harness drift
  resolve <loop>` files its answer from the transcript.

The review names one next step, the one with the highest conviction, and
what shows it delivered; the harness writes both into the `[dead-end]`
entry. Take that step, and only that one. If the stream loops again before
it passes, the step did not deliver: the next review is a handover to the
human (a one-page executive summary and a report of at most three pages),
every build and run stops, and you end the session. A `NEEDS-HUMAN`
verdict also waits for the human.

Do not restart the same attempt with cosmetic changes. Do not delete the
evidence of the failed path; the next session needs it.
