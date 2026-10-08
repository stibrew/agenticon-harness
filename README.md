# Boilerplate Long-horizon Harness for ICON climate model

A reusable scaffold for agentic work on the ICON climate model that outlasts a
single context window: the task is a file, the memory is a lab record in git,
every build and run is registered with its provenance and measured, and the
rules that keep an autonomous agent safe are enforced by the runtime, not only
written down.

Built for one machine at a time; the first target is a DGX Spark (GB10)
container with the NVIDIA HPC SDK, running ICON hybrid jobs (atmosphere on the
GPU, ocean on the CPU) through mkexp.

## Quick start

1. Fill in `solve.json`: the goal, the definition of done, the allowed scope,
   the ICON checkout (`icon.source-dir`, already on the right branch), where to
   build (`icon.build-dir`), the experiment config, and the git identity the
   agent commits with. The `_help` object explains every field.
2. Start the agent in this directory. With Claude Code: `claude`. The
   `SessionStart` hook prints the current state; the `Stop` hook refuses to end
   a session that leaves the lab record stale.
3. Push from the host yourself. The agent commits but never pushes, and never
   runs `sudo`; both are refused mechanically, and a third insistence shuts the
   harness down until a human runs `tools/bin/harness-guard reset`.

Agent instructions are in `AGENTS.md`. The tools are in `tools/bin/` and work
without any agent:

```bash
tools/bin/icon-build all
tools/bin/icon-experiment cpl_r2b4_gb10
tools/bin/icon-run cpl_r2b4_gb10 --change baseline
tools/bin/icon-status
tools/bin/icon-verify <run id> --set-baseline
```

Tests: `python3 -m unittest discover -s tests -t .`

## Layout

```
solve.json            the task
AGENTS.md             agent instructions, read natively by Claude Code and opencode
skills/               procedures, loaded by Claude Code and opencode via symlinks
agents/               subagents: verifier, plan-review
tools/bin/            CLIs: icon-build, icon-experiment, icon-run, icon-status,
                      icon-verify, harness-commit, harness-session, harness-guard,
                      harness-prompt, harness-hook
tools/harness/        the Python behind the CLIs
tools/verification/   output and log checks
tools/build_and_run_icon/gb10-hybrid/   the machine-specific ICON scripts
lab_record/           STATE.md, log.md, plan.md, backlog/, runs.csv, runs/, builds/
session_stats.csv     one row per agent session
tests/                unit tests; tests/baseline/ holds known-good references
workspace/            input/ (read-only), output/, tmp/
.claude/              Claude Code adapter: settings.json (permissions, hooks), symlinks
.openhands/           OpenHands adapter: setup.sh, hooks.json, legacy repo microagent
.agents/skills        symlink to skills/ for OpenHands and opencode
.opencode/            opencode adapter: opencode.json (permissions), agents
```

## Runtimes

The canonical files are runtime-neutral and live at the root. `AGENTS.md` is
read natively by Claude Code, OpenHands and opencode; `skills/` is reached
through the symlinks `.claude/skills` (Claude Code) and `.agents/skills`
(OpenHands, opencode). An agent built on the Claude API or the OpenHands SDK
gets the same instructions from `tools/bin/harness-prompt` (or from the SDK's
own `load_project_skills()`) and the same tools from `tools/bin/`. The
mechanical guards (command guard, stop gate, session stats) run as hooks under
Claude Code and OpenHands, from one script that speaks both hook dialects;
opencode gets the permission rules only.

## Boilerplate and instances

This repository is the boilerplate; every task runs in an instance:

```bash
git clone <boilerplate> my-task && cd my-task
tools/bin/harness-init --upstream <boilerplate>   # template lab record, blank task fields
# fill solve.json, start the agent
```

Feedback flows back without anyone editing three runtime configurations
by hand:

- In an instance, a session that finds something wrong or missing in the
  harness files it with `tools/bin/harness-feedback add` (the `learn` skill
  decides what qualifies); skills it writes land in `skills/`.
- In the boilerplate, a maintenance session runs
  `tools/bin/harness-harvest <instance path or URL> ...`, which turns the
  feedback, new or changed skills and hook errors into `lab_record/plan.md`
  tasks, then follows the `harvest` skill: apply, `tools/bin/harness-sync`,
  test, bump `VERSION`, commit. You push.
- Back in an instance, `tools/bin/harness-upgrade` fetches the new version
  and replaces the boilerplate-owned paths in one commit; instance files
  (`solve.json`, `lab_record/`, `tests/baseline/`, `workspace/`) are never
  touched, and no push is involved.

`tools/harness/policy.py` is the single source of the permission rules and
hook wiring; `harness-sync` renders `.claude/settings.json`,
`.opencode/opencode.json`, `.openhands/hooks.json`, the opencode agent
stubs and the skill symlinks from it, and `tests/test_adapters.py` fails
when a generated file drifts.

## Third-party content

Six skills are adapted from [umputun/cc-thingz](https://github.com/umputun/cc-thingz)
(MIT); see `skills/LICENSE-cc-thingz.txt`. The ICON build and run scripts
under `tools/build_and_run_icon/` carry ICON's BSD-3-Clause header.

[ICON](https://www.icon-model.org/) is an open-source climate model