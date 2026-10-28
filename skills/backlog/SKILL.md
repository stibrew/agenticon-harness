---
name: backlog
description: Deferred-work items in lab_record/backlog/, one file per item with a worth call, so later sessions neither lose them nor rediscover them. Use when a task or review produces something real that is not being fixed now, and when planning.
---

<!-- Adapted from umputun/cc-thingz plugins/workflow/skills/backlog (MIT, commit 99e1c8d). The interactive walk is removed; sessions here run unattended. -->

# backlog

`lab_record/backlog/` holds work that is real but not being done now: a
defect the task did not introduce, a fix whose blast radius exceeds its
value, an idea worth keeping. One file per item. It never gates anything.

## Item format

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

## Lifecycle

Create the file. When the work lands, `git rm` it in the same commit as the
fix. Dropping an item decided against is the same operation with a different
reason. There is no in-progress marker; the staged deletion is the state.

## Reading at planning time

List every item: `yes` first, then `later`, then `no`, oldest first within a
group. For each item with `where`, check the location still says what the
item claims; report a stale item as stale, not as work. Reading the backlog
is not permission to work it: an item becomes a task only when `plan.md`
says so, and then its deletion is part of that task's commit.

## Dedupe before writing

The `where` path and the slug find candidates; the defect each claims settles
it. A shared path alone is not a duplicate. If a new sighting sharpens an
existing item, edit that file rather than adding a second one.

## Rules

- Commit items with the lab record, never mixed into a code commit.
- Never change `worth` without a line saying why.
- Never post backlog items to an issue or merge request unless the task
  asks for it.
