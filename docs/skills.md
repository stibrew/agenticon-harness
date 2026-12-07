---
title: Skills
nav_order: 4
---

# Skills

A skill is a written procedure the agent reads before a kind of work: how
ICON is built here, what a Fortran routine needs before it can be changed,
what a speed claim must contain. Skills carry the domain knowledge so that
`solve.json` only has to carry the task.

## How they are used

```mermaid
flowchart LR
    A[AGENTS.md<br>always loaded] -->|names the skill<br>for each kind of work| B[SKILL.md<br>read when the work comes up]
    B -->|points to| C[reference/<br>standards, looked up on demand]
```

Only `AGENTS.md` and the one-line description of each skill are in the
agent's context from the start. A skill's text is read when its kind of work
comes up, and the long references (language and API standards) only when a
detail is needed. This keeps the context free for the task.

Skills live in `skills/` as plain Markdown. Claude Code and opencode both
find them there.

## What the skills cover

**Working method**

| Skill | Scope |
|---|---|
| `planning` | Writing the plan, carrying out a task end to end, work larger than one session, stress-testing a plan or a claim |
| `lab-record` | The formats of the lab record, session end, what to do at a phase boundary |
| `debugging` | Root-cause analysis when a fix did not hold, and what happens when the harness detects a loop |
| `git` | Commit rules: local commits only, path-scoped, never push |
| `writing-style` | Brief, direct prose for logs, commits and comments |
| `programming-style-guide` | Writing, testing and self-reviewing code, including a security pass |

**ICON**

| Skill | Scope |
|---|---|
| `icon-workflow` | The build, experiment, run and verify sequence on this machine, and its known traps |
| `performance` | Measure first, profile, memory hierarchy, honest scaling, what a speed claim needs |

**Languages and parallel models**

| Skill | Scope |
|---|---|
| `fortran` | Modern Fortran as ICON writes it |
| `modern-cpp` | C++20 for ICON, CMake, the Fortran/C++ bridge |
| `openacc` | OpenACC as ICON uses it on the GPU |
| `openmp` | CPU threading and target offload |
| `kokkos` | Performance-portable C++ |
| `mpi` | Halo exchange, reductions, decomposition |

The `port` extension adds `port-verification` when a task enables it.

## What skills are not

- **Not enforcement.** A skill is advice the agent is expected to follow.
  What must hold whatever the agent does is enforced elsewhere: the guard,
  the CLIs and the evidence checks ([Least privilege](least-privilege.md)).
- **Not permissions.** A skill grants no access. Reading the `git` skill
  does not let the agent push.
- **Not the task.** Skills say how to work; `solve.json` says what to do.
- **Not general.** They cover ICON on the supported machine profiles. Other
  models or schedulers are out of scope.

## Subagents

Four reviewers run in a fresh context, read-only, so that a check does not
inherit the assumptions of the session that did the work.

| Agent | Called |
|---|---|
| `plan-review` | Before a new plan is executed: does it solve the goal, inside the scope, without over-engineering? |
| `verifier` | Before a result is recorded or a definition-of-done item ticked |
| `dead-end-review` | When the harness detected a loop: root cause and one next step |
| `security-reviewer` | Before a pull request carries code, and when a guardrail file changes |

## Adding or changing a skill

Skills are part of the template, so a task session cannot edit them. A
session that learned something worth keeping records it in the lab record
for you to add. To have an agent work on skills, name `skills/` in
`allowed-scope.write`. Every skill must be listed in `AGENTS.md`; the test
suite checks it.
