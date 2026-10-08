---
name: harvest
description: Maintain the boilerplate from instance feedback - run harness-harvest, work the resulting plan.md tasks, regenerate the runtime adapters with harness-sync, test, bump VERSION, commit. Use in a session whose task is the harness itself, never in a task instance.
---

# harvest

The boilerplate learns from its instances. This skill is the maintenance
session's procedure; instances only produce feedback (see the `learn`
skill) and pull upgrades (`tools/bin/harness-upgrade`).

## Procedure

1. `tools/bin/harness-harvest <instance path or git URL> ...`. It collects
   `lab_record/harness-feedback/*.md`, skills that instances added or
   changed, and `.harness/hook-errors.log` (local paths only), copies them
   under `lab_record/harvest/<stamp>/` (staged skills under
   `.harness/harvest/<stamp>/skills/`), and appends one task per item to
   `lab_record/plan.md`, plus a release task.
2. Work the tasks in order. For each: read the copy, compare with the
   current target, decide. An item can be rejected; then a `[decision]`
   entry in `log.md` says why, so the next harvest does not re-argue it.
3. Edit only the root content: `AGENTS.md`, `skills/`, `agents/`,
   `tools/`, `tests/`, `tools/harness/policy.py`. Never the generated
   adapters (`.claude/settings.json`, `.opencode/opencode.json`,
   `.openhands/hooks.json`, `.opencode/agents/*`); `tools/bin/harness-sync`
   regenerates them and `tests/test_adapters.py` fails if they drift. A
   policy change (a new denied command, a new hook event) is one edit in
   `policy.py` and reaches all three runtimes.
4. `python3 -m unittest discover -s tests -t .` after every applied item.
5. A skill taken from an instance keeps the Agent Skills frontmatter
   (`name` equal to its directory, a `description` that says when to use
   it) and the `code-style` comment register.
6. Release: bump `VERSION` (patch for fixes, minor for new skills or tools),
   `[learned]` entries in `log.md` naming the instances, then
   `tools/bin/harness-commit -m "Harvest <date>" <paths>`. The push is the
   human's; file it under `Needs human`.

## Notes

- `harness-sync` rewrites the Claude Code settings file. Under Claude Code's
  auto mode the classifier treats that as self-modification, so run the
  maintenance session in a mode where the human approves edits.
- Instances record the harness `VERSION` in every feedback item; an item
  written against an older version may already be addressed.
- The boilerplate's own `lab_record/` is its maintenance record. Instances
  start clean through `tools/bin/harness-init`.
