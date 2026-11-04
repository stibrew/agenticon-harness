---
name: lab-record
description: Formats and rituals for lab_record - STATE.md, log.md, plan.md, backlog, runs.csv - plus session end, needs-human items and session stats. Use at session start, before ending a session, and whenever a result is recorded.
---

# lab-record

`lab_record/` is the memory that survives the context window. It is read by
an agent that remembers nothing, so write for that reader: concrete, dated,
with evidence.

## STATE.md (rewritten each session, under 100 lines)

```
# State
Task: <solve.json name> - <goal in one line>
Updated: <UTC> session <id>

## Status
<3-6 lines: where things stand, what is proven (run ids), what is not>

## Next step
<the single next action, concrete enough to start without thinking>

## Open questions
- ...

## Needs human
- `<exact command>` - <why>   (sudo, push, credentials, data outside the box)

## Runs of note
- <run_id>: <what it establishes>
```

## log.md (append-only)

One entry per event, newest last:

```
## 2026-10-08T12:00Z [run] cpl-20261008T120000Z
Change: ocean nproma 8 -> 16 (previous cpl-20261008T100000Z)
Evidence: icon verify pass; sdpd_total 41.2 vs 39.6; gpu_busy_frac 0.93
Result: keep.
```

Tags: `[run]`, `[build]`, `[decision]` (a call the task did not settle, with
the reason), `[deviation]` (departure from `plan.md`, with why),
`[dead-end]`, `[learned]`, `[refused]` (a sudo or push request),
`[needs-human]`, `[session]` (the end-of-session summary).

Every claim carries its evidence: run id, file path, command output.
Numbers, not adjectives. Write in the `writing-style` register.

## plan.md

```
# Plan: <name>
Definition of done: <copied from solve.json, one item per line>

### Task 1: <specific name>
- [ ] <action>
- [ ] <verification: icon verify, test, or comparison>
```

Tick boxes as soon as an item is done. A task discovered on the way gets a
`+` after its heading; a blocked one gets `!` and a line saying what blocks
it. The `plan-review` agent reviews the plan once it is written and after
major changes.

## backlog/

One file per deferred item. The `backlog` skill owns the format.

## runs.csv and runs/<id>/

Written only by `icon run`. The columns you influence: `change`, which says
what differs from `previous_run` and is the scientific content of the row,
and `notes`. `record` is the run directory. `source_dirty=yes` means the ICON
tree had uncommitted changes; the diff is in `runs/<id>/source.diff`, and the
run is not evidence for a conclusion.

## Session end

1. `log.md` entry `[session]`: what happened, what is proven, what failed.
2. Rewrite `STATE.md`.
3. Tick `lab_record/dod.md` for each definition-of-done item whose evidence is
   in, citing the ledger ids (`(evidence: V-...)`) that match its `needs`
   line; `tools/bin/harness session end --task-complete` refuses while any is
   unticked. With a GitHub source the session start syncs the issues
   (`tools/bin/harness dod sync` does it by hand); a retitled issue keeps
   its tick, an edited checklist line is a new item. Never close or edit
   the issues. When every box holds, `tools/bin/harness pr prepare` commits
   the session record on the PR branch and lists the push and PR commands
   under Needs human; the task is complete only after `tools/bin/harness pr
   status` reports `done` (merged, closing the issue).
4. `tools/bin/harness session end --outcome "<one line>" [--comment "..."]
   [--skills-gained skills/<name>] [--task-complete] [--emit-artifact]`.
   `--emit-artifact` writes the session's lab record, deliverables and
   `provenance.json` into `solve.json` `output.target-repo`.
5. `lab_record/`, `solve.json` and `session_stats.csv` are gitignored in the
   template. Commit ICON changes in the ICON tree on the branch `solve.json`
   `icon.branch` names (no prefix); the user commits the emitted artifact in
   the target repository if they want it persisted. Only a session whose
   checkout *is* the template commits the lab record
   (`tools/bin/harness commit -m "<subject>" lab_record session_stats.csv`).

The Claude Code `Stop` hook refuses to end a session that changed files or
registered a run without steps 2 and 4.

## Needs human

Anything that needs `sudo`, `git push`, credentials or data outside the
container: `tools/bin/harness session needs-human "<command>" "<why>"` adds
it to `STATE.md` and logs `[needs-human]`. Then continue with what does not
depend on it.

## tmp

`solve.json` `tmp.path` (default `workspace/tmp`) is scratch. With
`tmp.persist = no`, `harness session end --task-complete` empties it. A
session boundary never empties it.
