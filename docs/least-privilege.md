---
title: Least privilege
nav_order: 5
---

# Least privilege

The agent gets what the task needs and nothing more. It starts with read
access to the repository and write access to its own record. Everything else
you grant in `solve.json`, or keep for yourself.

## Who may do what

| Action | Agent | You |
|---|---|---|
| Read the repository and the ICON checkout | yes | yes |
| Write `lab_record/` notes, `workspace/output/`, `workspace/tmp/`, `/tmp` | yes | yes |
| Write anywhere else | only paths in `allowed-scope.write` | yes |
| Edit the harness itself (skills, tools, guard, `AGENTS.md`) | only if you name the path in the scope | yes |
| Write evidence (run records, ledger, baselines) | no, only the CLIs do | replace a baseline |
| Build and run ICON | through `icon build` and `icon run` only | yes |
| Commit | locally, with the identity in `solve.json` | yes |
| `git push`, `sudo`, changing git remotes | never | yes |
| Discard work (`git reset --hard`, `git clean`, ...) | never | yes |
| Read credentials (`~/.ssh`, tokens, `.env`, the environment) | denied | yes |
| Upgrade the harness, re-initialise the instance | never | yes, from a terminal |
| Close the task | only with every definition-of-done item evidenced | yes |

The agent is told to put anything it may not do under `## Needs human` in
`lab_record/STATE.md`, with the exact command, and to carry on with work
that does not depend on it.

## How a tool call is judged

```mermaid
flowchart TD
    A[Agent wants to run a command<br>or write a file] --> B{Runtime rules<br>deny list}
    B -- denied --> X[Refused and logged]
    B -- ok --> C{Guard reads the command<br>Claude Code hook}
    C -- sudo, push, credential read,<br>destructive git --> X
    C -- cannot be read<br>with certainty --> X
    C -- write outside the scope --> X
    C -- carries a secret --> Y[Security stop:<br>session ends until you clear it]
    C -- ok --> D[Runs]
    D --> E{A build or run?}
    E -- yes --> F[CLI takes the machine lock,<br>records provenance and evidence]
```

The guard fails closed: a command it cannot read is refused, so the agent
has to write simple commands with literal paths. Every refusal is logged in
`.harness/guard-denials.jsonl` and carried in the session artifact.

## The layers

From the outermost to the innermost. Each layer assumes the ones after
it can fail.

```mermaid
flowchart LR
    M[The machine<br>container or dedicated user<br>the real boundary] --> R[Runtime rules<br>allow and deny lists]
    R --> G[Guard<br>reads every command<br>and write]
    G --> C[CLIs<br>lock, provenance,<br>evidence, secret scan]
    C --> I[Instructions<br>AGENTS.md hard rules]
```

The guard and the rules narrow mistakes and the obvious injected command.
They are **not a sandbox**: code the agent runs through `python3` or `make`
can do whatever its user account can, and nothing here limits the network.
The machine is the boundary, so give the agent's account only what you
could accept losing. [Security model](security.md) lists what each layer
covers and the known gaps.

Under opencode there are no hooks. The runtime rules and its
ask-before-running policy for shell commands are the only enforcement
there, so prefer Claude Code for unattended sessions.

## Where to keep the agent's own keys

Claude Code and opencode need a credential to reach their model. Keep it
where the agent's shell does not see it.

- **Log in, do not export a key.** `claude auth login` and
  `opencode auth login` store the login in files the guard denies the agent
  any read of.
- **Keep keys out of the environment the agent starts in.** Every shell
  command the agent runs inherits it. Do not put `ANTHROPIC_API_KEY` or a
  provider key in `~/.bashrc`, `.env` or `pixi.toml`. If you must use a key,
  set it only on the command that starts the agent.
- **For no read access at all**, run the agent as its own user or in a
  container, with the credential outside it: for example a proxy on the
  host that adds the key, with `ANTHROPIC_BASE_URL` pointing at it.

`GH_TOKEN` for the issue workflow is the exception, because the CLIs need it
in the agent's environment. Use a fine-grained token for the issues of one
repository and nothing more.

## Before a long unattended session

- [ ] The agent runs in a container or account without push credentials,
      `sudo` or SSH keys.
- [ ] `GH_TOKEN` is unset, or a fine-grained token for one repository's
      issues.
- [ ] `allowed-scope.write` names only what the task changes.
- [ ] `run.timeout-s` and `build.timeout-s` are set, so a hung job cannot
      hold the machine.
- [ ] Issues named in `solve.json` were written by people you trust, or you
      have read them.

Afterwards, read `.harness/guard-denials.jsonl` and the `[decision]` and
`[deviation]` entries in `log.md`, and review the commits before you push.
