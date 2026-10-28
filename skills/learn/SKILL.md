---
name: learn
description: Capture reusable knowledge from a session into the right durable place - a new skill, AGENTS.md, or the lab record - and record it as skills gained. Use at the end of a significant session, or when a procedure was worked out that a later agent will need again.
---

<!-- Adapted from umputun/cc-thingz plugins/workflow/skills/learn (MIT, commit 99e1c8d). Destinations changed for this harness; the confirmation prompt is removed because sessions run unattended. -->

# learn

Review what this session discovered and write down what a later session
would otherwise have to rediscover.

## Destinations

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
- `lab_record/harness-feedback/<slug>.md`, through
  `tools/bin/harness feedback add --target <skills/x | AGENTS.md | tools/...
  | policy> --kind <fix | addition | removal> --title ... --body ...
  --evidence <run/session ids>`: something wrong or missing in the harness
  itself (a tool that misparsed a log, a skill step that does not hold on
  this machine, a command the guard should deny). The boilerplate harvests
  these; do not edit the harness tools in an instance beyond what the task
  needs.
- Never `~/.claude` or anything outside the repository: it does not survive
  the container.

## What qualifies

Include: a pattern seen in several places, a convention, a trap and its
diagnosis, a verification step, an operational fact (where a log is, which
command shows a thing), a performance observation with its run id.

Exclude: the specific bug fixed, the specific change made, temporary
workarounds, anything already in the skills, `AGENTS.md` or the ICON README
under `tools/build_and_run_icon/`.

Test each candidate: would this save a later agent time, and will it still
be true next month?

## Process

1. List the candidates from this session's work, with the evidence.
2. Read the existing skills and `AGENTS.md`; drop duplicates, or sharpen the
   existing text instead of adding.
3. Write each item to its destination, short and concrete, in the
   `code-style` comment register.
4. Log one `[learned]` entry naming what was written where, so the human
   sees it in the session report.
5. Nothing worth keeping is a valid outcome; say so and stop.
