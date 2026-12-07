---
title: Overview
nav_order: 1
---

# ICON long-horizon harness

A harness for agentic work on the [ICON](https://www.icon-model.org/)
climate model that outlasts a single context window. You describe one task
in a file, start Claude Code or opencode in the repository, and the harness
keeps the agent on the goal and inside the limits you set.

It does three things and otherwise stays out of the way:

- **Holds the task.** `solve.json` states the goal, the definition of done
  and the paths the agent may change. Every session starts from it.
- **Remembers.** A lab record in git (state, log, plan, runs, verification
  ledger) carries the work from one session to the next, so a fresh agent
  continues where the last one stopped.
- **Enforces.** The rules that matter are checked by the runtime, not only
  written down: no `sudo`, no `git push`, writes only in the allowed scope,
  results only from registered and verified runs, and a stop when the agent
  loops on the same failure.

```mermaid
flowchart LR
    H([You]) -->|write| S[solve.json<br>goal, scope, done-when]
    S --> A([Agent session<br>Claude Code or opencode])
    A <-->|read and update| L[(Lab record<br>in git)]
    A -->|build, run, verify| C[icon and harness CLIs]
    C -->|evidence| L
    G[Guard] -.->|denies what is<br>out of bounds| A
    L -->|session artifact| H
```

{: .warning }
> **Use agents at your own risk, and only after you know your system.** The
> harness lets an AI agent work for hours with little supervision. Its guard
> rails reduce the damage a mistaken agent can do; they are not a sandbox.
> Read [Least privilege](least-privilege.md) before a long session.

## Where it runs

Any ICON configuration (atmosphere, ocean, land, coupled) from icon-2026.10
on, on one machine without a scheduler:

| Machine profile | What it is |
|---|---|
| `gcc` (default) | Ubuntu 24.04 with GCC and OpenMPI, CPU only |
| `gb10` | DGX Spark with NVHPC, GPU atmosphere and CPU ocean |

## Where to go next

| Page | What it answers |
|---|---|
| [Getting started](getting-started.md) | How do I start a task? |
| [How it works](how-it-works.md) | What happens in a session, and what is evidence? |
| [Skills](skills.md) | What does the agent know how to do, and what not? |
| [Least privilege](least-privilege.md) | What can the agent touch, and where do my keys go? |
| [Security model](security.md) | What exactly does the guard cover, and what not? |
| [solve.json](solve-json.md) | Every field of the task file |

The agent's own instructions are in
[`AGENTS.md`](https://github.com/stibrew/agenticon-harness/blob/main/AGENTS.md),
which also lists every command of the two CLIs.
