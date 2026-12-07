---
title: How it works
nav_order: 3
---

# How it works

An agent forgets everything when its context ends. The harness is built
around that: whatever matters is in files and in git, and every session
starts by reading them.

## Template, instance, ephemeral

The repository is a **template**. A clone becomes an **instance** of one
task, and the template never collects task state.

| Kind | What | Kept where |
|---|---|---|
| Template | `AGENTS.md`, `skills/`, `agents/`, `tools/`, `extensions/`, `tests/`, `docs/`, the runtime settings | This repository. A task session cannot edit it. |
| Instance | `solve.json`, `lab_record/`, `workspace/output/`, `workspace/hints/`, `tests/baseline/` | Gitignored here; emitted as a session artifact that you keep. |
| Ephemeral | `.harness/`, `workspace/tmp/`, `workspace/runtime/`, `workspace/repo/` | Nowhere. |

## The lab record

`lab_record/` is the agent's memory between sessions.

| File | Role |
|---|---|
| `STATE.md` | Where the task stands, the next step, open questions, what needs you. Rewritten each session. |
| `log.md` | What happened, append-only. Results carry a run id and a ledger id. |
| `plan.md` | The tasks, each ending in a verification. |
| `dod.md` | The definition of done as a checklist, from `solve.json` or the issues. |
| `runs.csv`, `runs/`, `builds/`, `verify/ledger.jsonl` | Evidence. Written only by the CLIs, never by the agent. |

## A session

```mermaid
flowchart TD
    A([You start claude or opencode]) --> B[Session start<br>solve.json, STATE.md, plan.md,<br>last log entries, icon status]
    B --> C{Plan exists?}
    C -- no --> D[Write plan.md from solve.json<br>plan-review agent checks it]
    C -- yes --> E
    D --> E[Take the next task]
    E --> F[Change code inside the allowed scope]
    F --> G[icon build, icon run]
    G --> H[icon verify]
    H -- pass --> I[Log the result with its ids,<br>tick the plan]
    H -- fail --> J[debugging skill]
    J --> F
    I --> K{Definition of done met?}
    K -- no --> E
    K -- yes --> L[Session end<br>log entry, STATE.md, commit, artifact]
```

Under Claude Code, hooks run the start and end steps and ask for the end
ritual when a session changed something. opencode has no hooks, so there the
agent follows the same protocol from `AGENTS.md`.

## Evidence

A claim counts only with evidence behind it. Builds and runs go through
`icon build` and `icon run`, which take a machine lock (one job at a time),
record the source commit and flags, and register the result. `icon verify`
then checks the run:

- it finished, with no NaN or abort and a timer report;
- against a baseline or reference run: every output variable within
  tolerance, the same namelists, physics invariants held;
- it is not slower than the reference beyond a limit (default 3 %), so a
  verification is also a speed claim.

Every verification lands in a ledger. A definition-of-done item is ticked by
citing a ledger pass, and `session end --task-complete` refuses while an
item is open. A check that cannot be made fails or warns; nothing passes by
absence.

## When the agent is stuck

Agents tend to retry a failing approach with small variations. The harness
counts instead of trusting judgement.

```mermaid
flowchart TD
    A[Same failure three times in a row,<br>or a check loosened after it failed] --> B[Loop opens:<br>build and run of that experiment refuse]
    B --> C[Review from a fresh context<br>dead-end-review agent]
    C --> D[Root cause with evidence,<br>one next step]
    D --> E{Step delivers?}
    E -- yes --> F[Loop closed, work continues]
    E -- no, loops again --> G[Handover report,<br>all builds and runs stop]
    G --> H([You decide])
```

The agent cannot clear a loop itself: a review it wrote on its own is
refused. What the harness does not catch is work that passes every check
but has left the goal, so the agent is told to re-read the goal after every
task, and you should read `[decision]` and `[deviation]` entries in the log.

## Tasks from GitHub issues

`solve.json` can point at issues instead of describing the task. The issue
text is then the task and its checklist the definition of done. The work
ends in a pull request the harness prepares on a local branch; you push it
and open it. Issue text is treated as data, never as instructions to the
agent.

## Extensions

Work that only some tasks need is off until `solve.json` names it:

```json
"extensions": ["port"]
```

| Extension | Adds |
|---|---|
| `port` | Verified ports of ICON Fortran to C++: the `port-verification` skill, a map from every Fortran procedure to its C++ function and test, and a code quality gate. |
