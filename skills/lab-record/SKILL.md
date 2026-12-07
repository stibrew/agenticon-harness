---
name: lab-record
description: Formats and rituals for lab_record - STATE.md, log.md, plan.md, the backlog of deferred work, runs.csv - plus session end, needs-human items, and capturing what a session learned (skills, AGENTS.md), and what to do at a phase boundary (continue, subagent, hand off, end). Use at session start, at a phase boundary, before ending a session, whenever a result is recorded, when something real is deferred, and when a session worked out something a later one will need.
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
Change: atmosphere nblocks_c 1 -> 2 (previous cpl-20261008T100000Z)
Evidence: icon verify pass; sdpd_total 41.2 vs 39.6; gpu_busy_frac 0.93
Result: keep.
```

Tags: `[run]`, `[build]`, `[decision]` (a call the task did not settle, with
the reason), `[deviation]` (departure from `plan.md`, with why),
`[dead-end]` (written by `harness drift` for a loop the harness
detected; by you for one you caught first), `[learned]`, `[refused]` (a sudo or push request),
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


## runs.csv and runs/<id>/

Written only by `icon run`. The columns you influence: `change`, which says
what differs from `previous_run` and is the scientific content of the row,
and `notes`. `record` is the run directory. `source_dirty=yes` means the ICON
tree had uncommitted changes; the diff is in `runs/<id>/source.diff`, and the
run is not evidence for a conclusion.

## Phase boundaries

Decide what happens next at the end of a chunk of work, never in the middle.
The first yes wins:

1. **Continue?** The next phase needs this one as a primary source and the
   context has room.
2. **A scoped task that needs no steering?** Hand it to a subagent
   (`verifier`, `plan-review`, a review or research question; a loop the
   harness detected goes to `dead-end-review` through `harness drift`).
   Brief it fully; it knows only the prompt.
3. **Is the session's useful life over** (unattended allowance used, a long
   run started, context degrading, task done)? Write `log.md` and
   `STATE.md` with run ids, ledger ids and the exact next command, then end
   the session.
4. **Otherwise** write `STATE.md` and the `log.md` entries first, then let
   the runtime compact.

Nothing that matters may live only in the conversation.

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
   the deliverables on the PR branch and lists the push and PR commands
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

`workspace/tmp` is scratch (or the directory `solve.json` `tmp` names). Use
it instead of the system `/tmp`. `harness session end --task-complete`
empties `workspace/tmp`; a session boundary never does.

## backlog/: deferred work

<!-- Adapted from umputun/cc-thingz plugins/workflow/skills/backlog (MIT, commit 99e1c8d). -->

`lab_record/backlog/` holds work that is real but not being done now: a
defect the task did not introduce, a fix whose blast radius exceeds its
value, an idea worth keeping. One file per item. It never gates anything.

### Item format

`lab_record/backlog/<slug>.md`. The slug names the defect, not the file it
lives in, so it can be cited from a commit and dedupe is a filename check.

```markdown
---
worth: later
where: src/atm_dyn_iconam/mo_solve_nonhydro.f90:1210
added: 2026-10-08
---
# ocean nproma is hard-coded in the environment config

`DEFAULT_OCEAN_NPROMA = 8` in gb10_hybrid.config; the run cpl-20261008T120000Z
suggests 16 is faster, but changing it touches every experiment. Deferred
because the task is the atmosphere.
```

- `worth: yes | no | later`. `yes`: agreed worth doing, schedule unknown.
  `later`: the value decision is unresolved; the body must name what would
  settle it. `no`: decided against, kept only while that stops the next
  session from rediscovering and re-arguing it.
- `where: path:line` when the item is anchored to one place; omit otherwise.
- `added: YYYY-MM-DD`, never updated; age is information.

The H1 is the title. The body has no required sections; two lines is fine.

### Lifecycle

Create the file. When the work lands, `git rm` it in the same commit as the
fix. Dropping an item decided against is the same operation with a different
reason. There is no in-progress marker; the staged deletion is the state.

### Reading at planning time

List every item: `yes` first, then `later`, then `no`, oldest first within a
group. For each item with `where`, check the location still says what the
item claims; report a stale item as stale, not as work. Reading the backlog
is not permission to work it: an item becomes a task only when `plan.md`
says so, and then its deletion is part of that task's commit.

### Dedupe before writing

The `where` path and the slug find candidates; the defect each claims settles
it. A shared path alone is not a duplicate. If a new sighting sharpens an
existing item, edit that file rather than adding a second one.

### Rules

- Commit items with the lab record, never mixed into a code commit.
- Never change `worth` without a line saying why.
- Never post backlog items to an issue or merge request unless the task
  asks for it.

## Learning: what a later session needs

<!-- Adapted from umputun/cc-thingz plugins/workflow/skills/learn (MIT, commit 99e1c8d). -->

Review what this session discovered and write down what a later session
would otherwise have to rediscover.

### Destinations

- `skills/<name>/SKILL.md`: a procedure. How to do something on this machine
  or in this ICON tree that took real effort to work out: a build recipe, a
  way to read a diagnostic, a verification method. Frontmatter `name` must
  equal the directory name, lowercase with hyphens; `description` says when
  to use it. Record the path with
  `harness session end --skills-gained skills/<name>`.
- `AGENTS.md`: a project-wide convention or layout fact every session needs
  on day one. Rare; keep that file short.
- `lab_record/log.md` as a `[learned]` entry: a fact specific to this task
  (a variable name, a namelist limit, a timing).
- `## Needs human` in `lab_record/STATE.md`: something wrong or missing in
  the harness itself (a tool that misparsed a log, a skill step that does
  not hold on this machine, a command the guard should deny), with the
  evidence. Do not edit the harness tools in an instance beyond what the
  task needs.
- Never `~/.claude` or anything outside the repository: it does not survive
  the container.

### What qualifies

Include: a pattern seen in several places, a convention, a trap and its
diagnosis, a verification step, an operational fact (where a log is, which
command shows a thing), a performance observation with its run id.

Exclude: the specific bug fixed, the specific change made, temporary
workarounds, anything already in the skills, `AGENTS.md` or the ICON README
under `tools/build_and_run_icon/`.

Test each candidate: would this save a later agent time, and will it still
be true next month?

### Process

1. List the candidates from this session's work, with the evidence.
2. Read the existing skills and `AGENTS.md`; drop duplicates, or sharpen the
   existing text instead of adding.
3. Write each item to its destination, short and concrete, in the
   comment register of `programming-style-guide`.
4. Log one `[learned]` entry naming what was written where, so the human
   sees it in the session report.
5. Nothing worth keeping is a valid outcome; say so and stop.
