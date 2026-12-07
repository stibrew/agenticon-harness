---
title: Getting started
nav_order: 2
---

# Getting started

One clone of the harness holds one task. Three steps start it.

![From a fresh clone to the first session](demo/harness-demo.gif)

## You need

- An ICON checkout (icon-2026.10 or later) and the toolchain of your machine
  profile. The harness never clones ICON.
  [esm-agents-containers](https://github.com/stibrew/esm-agents-containers)
  has an image per machine profile and starts the agent inside it, without
  sudo or your keys: `bin/sandbox run gb10 --task my-task --icon ~/src/icon`.
- [Claude Code](https://code.claude.com/docs) or
  [opencode](https://opencode.ai), logged in. See
  [where to keep its keys](least-privilege.md#where-to-keep-the-agents-own-keys).
- Python 3.12 with numpy, xarray, zarr, netCDF4 and PyYAML. `pixi install`
  provides them from `pixi.lock`.

## 1. Clone and initialise

```bash
git clone https://github.com/stibrew/agenticon-harness my-task
cd my-task
./agenticon init
```

`init` turns the clone into an *instance*: it writes an empty `solve.json`
and the `lab_record/` directory. Both are gitignored, so the harness itself
stays a clean template.

## 2. Describe the task

Edit `solve.json`. It holds what a good issue holds, plus where the agent
may work:

```json
{
    "name": "nproma-sweep",
    "goal": "Find the fastest nproma for cpl_r2b4 with output identical to the baseline",
    "background": "Why the task exists, what was tried",
    "description": "What to do, concrete enough for an agent with no memory",
    "hints": "Where to look first",
    "definition-of-done": [
        "Baseline run verified and set",
        "Every nproma run verified against the baseline",
        "Fastest nproma recorded in STATE.md"
    ],
    "allowed-scope": {"write": ["workspace/repo/icon/src/atm_dyn_iconam/"]},
    "icon": {
        "source-dir": "./workspace/repo/icon",
        "build-dir": "./workspace/runtime/build",
        "machine": "gcc",
        "experiment": "cpl_r2b4"
    },
    "git": {"user-name": "Your Name", "user-email": "you@example.org"}
}
```

Three fields set the limits of the session:

- `goal` and `definition-of-done` say when the task is finished. The task
  cannot be closed while an item is open.
- `allowed-scope.write` lists the paths the agent may change, relative to
  the harness root or absolute. Keep it as small as the task allows.
- `git` is the identity of the agent's local commits.

The task can instead come from GitHub issues, and optional parts such as
port verification are switched on here. [solve.json](solve-json.md) has
every field.

## 3. Start a session

Start the agent in a shell, in the repository:

```bash
claude        # or: opencode
```

Then tell it to begin. The agent reads `AGENTS.md`, `solve.json` and the
lab record, writes a plan, and works through it. You can leave a session
unattended. Start it yourself in a terminal: the harness has no headless
or autopilot mode.

A task usually takes several sessions. Start the next one the same way; it
picks up from the lab record.

## What you get back

```mermaid
flowchart LR
    S[Session ends] --> R[lab_record/<br>state, log, plan, runs]
    S --> C[Local commits<br>harness and ICON checkout]
    S --> A[Session artifact<br>with provenance]
    R & C & A --> H([You review,<br>then push])
```

- `lab_record/STATE.md` says where the task stands and what needs you
  (`## Needs human`).
- `lab_record/log.md` lists what happened, with a run id and a ledger id for
  every result.
- Commits are local. **You push**; the agent never does.
- `./agenticon session end --outcome "..." --emit-artifact` writes the
  session's record, deliverables and `provenance.json` to
  `workspace/output/harness-artifacts/`, for you to keep where the
  implementation lives.

After an unattended session, read `.harness/guard-denials.jsonl` (every call
the guard refused) and the `[decision]` and `[deviation]` entries in
`log.md`.

## Without an agent

`./agenticon <command>` is short for `tools/bin/harness <command>`. The two
CLIs the agent works through also work by hand:

```bash
tools/bin/icon build
tools/bin/icon experiment cpl_r2b4
tools/bin/icon run cpl_r2b4_gcc --change baseline
tools/bin/icon status
tools/bin/icon verify <run id> --set-baseline
```

Each has `--help`.

## Updating the harness

`./agenticon upgrade` replaces the template files with the current ones and
leaves your instance files alone. Run it yourself from a terminal; it
refuses inside an agent session.
