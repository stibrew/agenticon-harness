# ICON long-horizon harness

Agentic work on the ICON climate model that outlasts a single context window:
the task is a file (`solve.json`), the memory is a lab record in git, every
build and run is registered with its provenance and measured, and the rules
that keep an autonomous agent safe are enforced by the runtime, not only written
down. Built for one machine at a time — the first target is a DGX Spark (GB10)
container with the NVIDIA HPC SDK, running ICON hybrid jobs (atmosphere on the
GPU, ocean on the CPU) through mkexp.

This repository is a **template**. It is not a workspace: you clone it, turn the
clone into an *instance*, run sessions on one task, and emit each session's work
as an **artifact** you decide whether to keep. The template itself never
accumulates task state.

## The recommended workflow

![One example task, from a fresh clone to the emitted session artifact](docs/demo/harness-demo.gif)

The demo runs every command for real on a throwaway clone; ICON itself is not
built or run (that needs the GB10 machine). Re-render it after the CLIs change
with `vhs docs/demo/harness-demo.tape`.

```text
   clone the template            turn it into an instance         run the task
   ───────────────────           ────────────────────────         ────────────
   git clone <boilerplate>  ──▶  harness init              ──▶   edit solve.json
        my-task                       harness sync                start the agent
                                                                 run sessions
                                                                        │
        review + push                                                each session
   ◀────────────────────────────  harness artifact emit  ◀──────────────┘
   commit the artifact in              (writes the lab
   the target repo if you              record + provenance
   want it persisted                   next to the work)
```

### 1. Clone the template and make an instance

```bash
git clone <boilerplate> my-task && cd my-task
tools/bin/harness init                            # create solve.json, lab_record/
tools/bin/harness sync                            # write the runtime adapters
```

`harness init` is the only thing that creates the instance files
(`solve.json`, `lab_record/`, `session_stats.csv`, `tests/baseline/`,
`workspace/output/`); they are gitignored in the template, so a fresh clone has
none of them.

### 2. Describe the task

Fill in `solve.json` — the goal, the definition of done, `allowed-scope.write`,
the ICON source and build paths, and `output.target-repo` (the repository the
artifact should land next to). Fields are documented below. Then seed the
checklist the task cannot be closed without:

```bash
tools/bin/harness dod init        # lab_record/dod.md, one box per definition-of-done item
```

### 3. Run the sessions

Start the agent in this directory (Claude Code: `claude`; other runtimes read
`AGENTS.md`). The `SessionStart` hook prints the current state; the `Stop` hook
refuses to end a session that leaves the lab record stale. The agent works the
task one step at a time, always through the two CLIs:

```bash
tools/bin/icon build all        # detached by default; --wait to block
tools/bin/icon experiment cpl_r2b4_gb10
tools/bin/icon run cpl_r2b4_gb10 --change baseline
tools/bin/icon status
tools/bin/icon verify <run id> --set-baseline
```

`icon verify` against a reference is a **speed claim**: the run fails if it is
slower than the reference beyond `verify.max-slowdown-pct` (default 3) or if the
timing is not comparable. The tools work with no agent at all.

### 4. Commit at the session checkpoint

The commit unit is the **session**, not a batch of changed files: the harness
repo gets one checkpoint commit per session.

```bash
tools/bin/harness commit -m "<subject>" lab_record session_stats.csv
```

A second commit in the same session is refused (`--force` splits one
deliberately). ICON-tree commits are the exception and are free — a run needs
its source committed before it starts:

```bash
tools/bin/harness commit --repo icon -m "<subject>" <paths>
```

### 5. Emit the artifact

At the end of a session (the agent does this, or you do):

```bash
tools/bin/harness session end --outcome "<one line>" [--task-complete] [--emit-artifact]
```

`--emit-artifact` writes `harness-artifacts/<task>/<session>/` into
`output.target-repo`:

```text
harness-artifacts/<task>/<session>/
  solve.json            snapshot of the task definition
  lab_record/           the durable memory (STATE, log, plan, dod, runs.csv, runs/)
  deliverables/         workspace/output/
  session_stats.csv     this session's row
  provenance.json       harness version + commit, session id, run/build ids, ICON commit
```

The template repository stays clean; commit the artifact in the **target repo**
if you want it persisted. `harness artifact emit|show` does the same on demand.

### 6. Review and push

Commits are local. **Push yourself** — the agent commits but never pushes, and
never runs `sudo`; both are refused mechanically, and a third insistence shuts
the harness down until a human runs `tools/bin/harness guard reset`.

## Three kinds of file

| Kind | Lives in | Committed where |
|---|---|---|
| **Template** | `AGENTS.md`, `README.md`, `LICENSE`, `VERSION`, `skills/`, `agents/`, `tools/`, `tests/` (except baselines), `docs/`, `pixi.toml`/`pixi.lock`, the adapters | the boilerplate repository, via `harness upgrade` |
| **Instance** | `solve.json`, `lab_record/`, `session_stats.csv`, `tests/baseline/`, `workspace/output/.gitkeep` aside | never in the boilerplate; emitted as an artifact and, if you choose, committed in the target repo |
| **Ephemeral** | `.harness/`, `workspace/tmp/`, `workspace/runtime/`, `workspace/repo/`, run logs and model output | never |

A task session must not edit the template (`AGENTS.md` hard rule 3): that is
what stops the harness drifting with every task. A template fix goes through
`harness feedback add` (harvested centrally), or a **maintenance session**
started with `HARNESS_MAINTENANCE=1`. Enforced under Claude Code by the
`PreToolUse` hook, which denies a file edit or a shell command that writes a
template path.

## Environment (pixi)

The test and development environment is packaged with
[pixi](https://pixi.sh); a system python is not needed.

```bash
pixi install        # resolve from pixi.lock and create .pixi/envs/
pixi run test       # the full unittest suite, no skips
pixi run sync       # read-only adapter-drift check
pixi run sync-write # rewrite the adapters from policy.py
```

The `default` environment is python 3.12 with numpy, xarray, zarr, netCDF4 and
PyYAML. The `build` environment adds the generic tooling `build-icon.sh` expects
(`bash`, `coreutils`, `git`, `make`):

```bash
pixi install -e build     # or: pixi run -e build <task>
```

**The NVHPC SDK is not provided by pixi.** `nvfortran`, `nvc` and the MPI it
ships are a container/system install on the GB10 target; see
`tools/build_and_run_icon/gb10-hybrid/README.md`.

`pixi.lock` is committed in the template so a fresh clone resolves the identical
environment. `pixi install --locked` is the staleness gate (non-zero when the
lock does not match `pixi.toml`); after editing `pixi.toml`, run `pixi install`
to refresh the lock and commit both. `harness init` warns when the lock is
missing or stale.

## solve.json

| Field | Meaning |
|---|---|
| `name` | Short slug. Prefixes run ids and, when `icon.branch` is empty, names the ICON work branch. |
| `goal` | One sentence: what must be true when the task is done. |
| `background` | Why the task exists: prior work, known failures, what has been ruled out. |
| `description` | What to do, concrete enough for a fresh agent with no memory of any earlier conversation. |
| `hints` | Where to look first, what to try, what to avoid. |
| `references` | Papers, issues, docs, paths. One entry per item. |
| `definition-of-done` | Checks that must pass, one per entry. Mirrored as boxes in `lab_record/dod.md`; `harness session end --task-complete` refuses while any is unticked. An entry is a string, or `{"item": "...", "evidence": {...}}` (or a list of requirements): `kind` (`run`, `compare`, `quality`), `exp`, `against` (`baseline`, `ref`), `env`, `subject` (glob), `min`. A ticked structured item must cite canonical ledger passes that match. |
| `github` | Optional. The work comes from GitHub issues. `{"repo": "owner/name", "issues": [12]}` (or `"issues": 12`): the session start prints each issue as the task, and its checklist is the definition of done: every `- [ ] text` line is an item, `<!-- dod-evidence: {...} -->` on the line gives it structured evidence, a fenced `dod-evidence` block adds an item for the issue as a whole (an issue with neither is one item). Or, instead of `issues`: `"milestone": "<title or number>"` and/or `"project": {"owner": "...", "number": N, "status": [...]}` with `"exclude-labels": [...]`, to take every issue of a milestone or board. Needs `GH_TOKEN`/`GITHUB_TOKEN` for private repositories and project boards. Read-only towards GitHub. With `issues`, the work is done only through merged PRs that close them: `harness pr prepare [--issue N | --packet NAME]` commits deliverables only on a branch from `pr.base` in `output.target-repo` (which must be a clone of `repo`): each issue's `workspace/output/reports/issue-N/` (must hold `report.md`) as `<milestone-slug>/issue-N/`, plus declared code from `output.work-branch`; the human pushes and opens the PR. The session artifact (lab record, ledger, provenance) stays local in `workspace/output/artefacts/<packet-NAME or issue-N>/`. `"packets": {"p1": [14, 16]}` groups issues into one PR each (branch `packet-p1`); `"packet-paths": {"p1": ["target_ocean_model/ocean"]}` the code a packet carries. `"packet-source": {"p5": "ocean-port-cp2"}` the work branch a packet takes its code from (default `output.work-branch`), so a later checkpoint's code never reaches an earlier checkpoint's PR; such a branch is listed in `output.work-branches` `{"ocean-port-cp2": "<its checkout, a git worktree of the target repo>"}` and committed with `harness commit --repo target --branch ocean-port-cp2`. `"pr": {"base": "main", "paths": [...], "required": [...]}`: `base` (default `main`) is the branch PRs start from and open against; `paths` the code the plain and `--issue` PRs carry; `required` globs that must exist in the local session artifact (default STATE.md, log.md, plan.md, dod.md, the ledger and provenance.json). (`definition-of-done-source.github`, the 0.4.0 name, still works.) |
| `allowed-scope.write` | Paths (in the ICON tree and the harness) the agent may change. Everything else is read-only. Enforced: the Claude Code `PreToolUse` hook denies an Edit/Write — and a shell command that writes — outside it; the opencode adapter pre-approves only `lab_record/`, `workspace/output/`, `workspace/tmp/` and `tests/baseline/`. |
| `allowed-scope.read-only` | Paths that need an explicit warning. |
| `allowed-scope.budget` | Caps on `sessions` and `gpu-hours`. The agent stops and reports when either is reached. |
| `icon.source-dir` | An existing ICON checkout; relative paths start here. The harness never clones. |
| `icon.branch` | The branch the checkout must be on, used as-is (no `agent/` prefix). If empty, defaults to `name`. The harness checks it and warns; it never creates or switches branches. |
| `icon.build-dir` | Where builds, venv and experiments go; empty means `<source-dir>/experiments`. Ending it in `{series}` gives one directory per iteration (`baseline`, `increment_build1`, ...); `icon build --new` allocates the next, `--env NAME` selects one. |
| `icon.experiment` | mkexp config name (e.g. `cpl_r2b4_gb10`) or path, used for baseline and verification runs. |
| `git` | Identity for the agent's commits in both repositories. It only commits, never pushes, never adds a co-author trailer. |
| `tmp` | Scratch location, default `workspace/tmp`. `persist: "no"` lets `harness session end --task-complete` empty it. |
| `run.path` | Where `runs.csv` and `runs/<run_id>/` go, default `lab_record/`. |
| `output.target-repo` | Where `harness artifact emit` writes the session artifact, default `workspace/output`. Point it at the repository where the implementation lives. |
| `output.work-branch` | Optional. The branch of `output.target-repo` that code living in that repository is committed on (`harness commit --repo target`); `harness pr prepare` copies the declared code paths from it onto each PR branch. Created by the human; the harness only checks it. |
| `run-gate` | Optional. With `enabled` (default `false`; `icon run --gate` turns it on for one run, `--no-gate` off) `icon run` waits for an idle machine before starting: `max-load` (1-minute load, 1.5), `max-gpu-pct` (5, GPU runs only), `checks` (3 in a row), `interval-s` (10), `timeout-s` (1800, then the run starts and is marked), `max-foreign-cores` (1.0: CPU cores of other users during a run above which its timing is not comparable; measured whether the gate is on or not), `lock-wait-s` (7200: how long a run or build started while another job holds the machine lock queues for it before it fails). |
| `run.timeout-s` / `build.timeout-s` | Optional wall-clock limit for a job. When it expires the process group is killed and the job is recorded failed, so a hung ICON run or build cannot hold the machine lock. Absent or `0` disables. |
| `verify.max-slowdown-pct` | How much slower than the reference `icon verify` tolerates before a run fails (default 3). A check against `--ref` or `--baseline` is a speed claim: the slowdown gate and the timing checks apply, and `--no-strict-timing` relaxes the latter. |
| `verify.reference-env` | Build series member the reference implementation runs from (e.g. `baseline`). `--set-baseline` refuses runs from any other member; unset, `reference provenance` warns. |
| `verify.namelist-allow` | fnmatch patterns over `<file>:<group>.<key>` of namelist keys that may differ from the reference (e.g. `NAMELIST_oce:parallel_nml.*`). Any other difference fails. |
| `verify.physics` | Physics invariants checked on every run: `"ocean"` (bounds on to, so, sea ice; salt and volume drift against the reference), a list of rules (`var`, `min`, `max`, `max-rel-drift`, `match-ref-drift`, `optional`), or a map from EXP_ID patterns to either (`{"oce_omip_*": "ocean", "oce_div_*": []}`; first match wins, no match means no rules). |
| `verify.manual-tolerance-ok` | `true` when the human accepts baseline tolerances set by hand (`--rtol/--atol` at `--set-baseline`); otherwise they fail. Ensemble-derived tolerances (`--tolerance-from`) need no approval. |
| `verify.dod-evidence` | `"required"`: every ticked `dod.md` item cites a canonical ledger pass (`(evidence: V-...)`). Default `"optional"`: cited ids are checked, uncited ticks pass. |
| `quality` | The `icon quality` gate: `commands` (name, cmd), `coverage` (cmd, `min-line-pct`, `regex`), `portmap` (path), `executable` (for the link check), `cwd`, `timeout-s`, `required` (default all three parts). See `tools/verification/quality.py`. |
| `port.excluded-approved` | Fortran procedures (`module::procedure`) the human has approved leaving out of the port. Any other `excluded` port-map entry fails. |

## Command reference

| Command | Purpose |
|---|---|
| `icon build [step]` | Build ICON through `build-icon.sh` under the machine lock; detached, `--wait` to block. |
| `icon experiment [config] [KEY=VALUE ...]` | Generate the mkexp run scripts for the current build. |
| `icon run EXP --change "..."` | Launch a run detached, sample the GPU, parse timers, register it in `runs.csv`. |
| `icon status` | Lock, running jobs, last runs and builds. |
| `icon verify RUN [--baseline \| --ref RUN]` | Log, timers, GPU, outputs (every file, variable, coordinate), namelists, physics, reference provenance, SDPD, slowdown gate; one ledger record per call. `--set-baseline [--tolerance-from RUNS]` sets a baseline once. |
| `icon compare REF CAND` | Compare two output sets (files, zarr stores or directories paired by relative path), e.g. kernel savepoints; ledger record. |
| `icon portmap init\|check MAP` | The Fortran-to-C++ port map: inventory, then check for unmapped procedures, stubs and linked Fortran originals. |
| `icon quality` | The software-engineering gate in `solve.json` `quality`; ledger record. |
| `harness init` | Turn a clone into a fresh instance. |
| `harness sync [--check]` | Regenerate / check the runtime adapters from `tools/harness/policy.py`. |
| `harness session start \| end \| needs-human \| reconcile \| status` | Session ritual helpers; `--emit-artifact` on `end`. |
| `harness pr prepare \| status [--issue N \| --packet NAME]` | Finish a `github.issues` task through PRs that close the issues: prepare a deliverables-only branch, then follow it to merge. |
| `harness dod show \| init \| sync` | The definition-of-done checklist; `sync` reads the GitHub milestone or board. |
| `harness artifact emit \| show` | Emit the session's lab record, deliverables and `provenance.json`. |
| `harness commit -m SUBJECT [-l LINE] PATH ...` | The session's checkpoint commit with the `solve.json` identity; one per session, `--repo icon` for the free pre-run ICON commit, `--repo target` for code in `output.target-repo` on `output.work-branch`. |
| `harness guard strike \| status \| reset \| check` | sudo/push policy and the three-strike shutdown. |
| `harness feedback add ...` | File feedback about the harness for the boilerplate to harvest. |
| `harness upgrade [--url URL]` | Pull newer boilerplate paths into an instance (one commit, no merge). |
| `harness harvest SOURCE ...` | Boilerplate maintenance: collect instance feedback into `plan.md`. |

`AGENTS.md` is the full reference: layout, hard rules, session protocol, and what
each runtime (Claude Code, opencode, API) gets. Agents load it on their own; it
reads fine for humans too.

## Where things are

| Path | Role |
|---|---|
| `AGENTS.md` | The agent reference and the project's hard rules. |
| `solve.json` | Instance. The task definition. |
| `lab_record/` | Instance. `STATE.md`, `log.md`, `plan.md`, `dod.md`, `runs.csv`, `runs/`, `backlog/`. |
| `tools/bin/` | Template. The `icon` and `harness` CLIs. |
| `tools/build_and_run_icon/` | Template. The machine-specific ICON build and run scripts. |
| `skills/`, `agents/` | Template. Procedures and subagent definitions. |
| `tests/` | Template. Harness unit tests; `tests/baseline/` is instance state. |
| `docs/demo/` | Template. The README demo GIF, its VHS tape and the example `solve.json`. |
| `workspace/` | `input/` read-only data, `output/` deliverables, `tmp/` scratch. |

## Third-party content

Six skills are adapted from [umputun/cc-thingz](https://github.com/umputun/cc-thingz)
(MIT); see `skills/LICENSE-cc-thingz.txt`. The specification references
under `skills/{openacc,openmp,mpi,fortran,modern-cpp}/reference/` are
adapted from [szaghi/claude-skills-hpc](https://github.com/szaghi/claude-skills-hpc)
(CC BY 4.0); see `skills/LICENSE-claude-skills-hpc.txt` for the changes
made. `implement`, `tdd`, `codebase-design`,
`improve-codebase-architecture`, `wayfinder`, `grilling`,
`domain-modeling` and `spec-standards-review` (upstream `code-review`,
renamed so it does not shadow Claude Code's built-in `/code-review`) are
adapted from
[mattpocock/skills](https://github.com/mattpocock/skills) (MIT, see
`skills/LICENSE-mattpocock-skills.txt`), and `code-maintainability` from
[B4san/AC-framework](https://github.com/B4san/AC-framework) (MIT, see
`skills/LICENSE-ac-framework.txt`); each has an "In this harness" section
added, `disable-model-invocation` removed so the agent can use them, and
wayfinder's research branches replaced by local notes. `ask-sid` is this
harness's own router, inspired by mattpocock's `ask-matt`. The ICON build and run scripts under
`tools/build_and_run_icon/` carry ICON's BSD-3-Clause header.

[ICON](https://www.icon-model.org/) is an open-source climate model.
