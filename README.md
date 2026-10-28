# Boilerplate Long-horizon Harness for ICON climate model

A reusable scaffold for agentic work on the ICON climate model that outlasts a
single context window: the task is a file, the memory is a lab record in git,
every build and run is registered with its provenance and measured, and the
rules that keep an autonomous agent safe are enforced by the runtime, not only
written down.

Built for one machine at a time; the first target is a DGX Spark (GB10)
container with the NVIDIA HPC SDK, running ICON hybrid jobs (atmosphere on the
GPU, ocean on the CPU) through mkexp.

## How it is used

The repository is a **template**. Clone it, turn the clone into an *instance*
with `harness init`, run sessions on the task in `solve.json`, and emit the
session's work as an **artifact** with provenance. Three kinds of file:

| Kind | Lives in | Committed where |
|---|---|---|
| **Template** | `AGENTS.md`, `README.md`, `skills/`, `agents/`, `tools/`, `tests/` (except baselines), `VERSION` | the boilerplate repository, via `harness upgrade` |
| **Instance** | `solve.json`, `lab_record/`, `session_stats.csv`, `tests/baseline/`, `workspace/output/` | never in the boilerplate; emitted as an artifact and, if the user chooses, committed in the **target repo** |
| **Ephemeral** | `.harness/`, `workspace/tmp/`, `workspace/runtime/`, `workspace/repo/`, run logs and model output | never |

A task session must not edit the template (`AGENTS.md` hard rule 3): a template
fix goes through `harness feedback add`, or a maintenance session started with
`HARNESS_MAINTENANCE=1`. This is what stops the boilerplate drifting with every
task.

## Quick start

```bash
git clone <boilerplate> my-task && cd my-task
tools/bin/harness init --upstream <boilerplate>   # blank task, empty lab record
tools/bin/harness sync                            # write the runtime adapters
```

1. Fill in `solve.json` (fields below), including `output.target-repo` — the
   repository the artifact should land next to.
2. Start the agent in this directory. With Claude Code: `claude`. The
   `SessionStart` hook prints the current state; the `Stop` hook refuses to end
   a session that leaves the lab record stale.
3. At the end of a session, `tools/bin/harness session end --emit-artifact`
   writes `harness-artifacts/<task>/<session>/` (lab record, deliverables,
   `provenance.json`) into `output.target-repo`. Commit it there if you want it;
   the template repository stays clean.
4. Push from the host yourself. The agent commits but never pushes, and never
   runs `sudo`; both are refused mechanically, and a third insistence shuts the
   harness down until a human runs `tools/bin/harness guard reset`.

The tools work without any agent:

```bash
tools/bin/icon build all        # detached by default; --wait to block
tools/bin/icon experiment cpl_r2b4_gb10
tools/bin/icon run cpl_r2b4_gb10 --change baseline
tools/bin/icon status
tools/bin/icon verify <run id> --set-baseline
```

### With pixi

The test and dev environment is packaged with [pixi](https://pixi.sh); the
system python is not needed.

```bash
pixi install        # resolve from pixi.lock and create .pixi/envs/
pixi run test       # the full unittest suite (python 3.12 + the science deps)
pixi run sync       # read-only check that .claude/.opencode match policy.py
pixi run sync-write # rewrite the adapters from policy.py
```

`pixi run test` runs `python3 -m unittest discover -s tests -t .` inside the
`default` environment: python 3.12, numpy, xarray, zarr, netCDF4 and PyYAML,
which is what the suite needs to run with no skips. `pixi run sync` is
`tools/bin/harness sync --check`, the read-only adapter-drift check (the
writing form is `pixi run sync-write`). `pixi run icon` and `pixi run harness`
forward to the two CLIs; because those take the machine lock and talk to the
system/NVHPC toolchain, the pixi task only passes the arguments through.

The `build` environment adds the generic tooling `build-icon.sh` expects
(`bash`, `coreutils`, `git`, `make`):

```bash
pixi install -e build     # or: pixi run -e build <task>
```

**The NVHPC SDK is not provided by pixi.** `nvfortran`, `nvc` and the MPI it
ships are a container/system install on the GB10 target, not a conda package;
the `build` environment only carries the generic build tooling around it. See
`tools/build_and_run_icon/gb10-hybrid/README.md` for how the SDK is obtained.

#### pixi.lock staleness policy

`pixi.lock` is **committed in the template** (not gitignored): a fresh clone
should resolve the identical environment, so the lock travels with `pixi.toml`
through `harness upgrade` exactly like any other template file. A stale lock
is the failure mode to prevent, so it is made **detectable**:

```bash
pixi install --locked   # exits non-zero if pixi.lock is stale vs pixi.toml
```

`--locked` aborts when the lock does not match the manifest, so it works as a
staleness gate (CI, or a pre-commit check). `--frozen` installs from the lock
as-is and never rewrites it; plain `pixi install` rewrites the lock when it is
stale.

**Refresh:** after editing `pixi.toml`, run `pixi install` (or `pixi lock`) to
rewrite `pixi.lock`, then commit both files together. Run
`pixi install --locked` before committing to confirm the lock is up to date.

## solve.json

| Field | Meaning |
|---|---|
| `name` | Short slug. Names the ICON work branch (`agent/<name>`) and prefixes run ids. |
| `goal` | One sentence: what must be true when the task is done. |
| `background` | Why the task exists: prior work, known failures, what has been ruled out. |
| `description` | What to do, concrete enough for a fresh agent with no memory of any earlier conversation. |
| `hints` | Where to look first, what to try, what to avoid. |
| `references` | Papers, issues, docs, paths. One entry per item. |
| `definition-of-done` | Checks that must pass, one per entry. The verifier applies them literally, so vague entries are not accepted. |
| `allowed-scope.write` | Paths (in the ICON tree and the harness) the agent may change. Everything else is read-only. Enforced: the Claude Code `PreToolUse` hook denies an Edit/Write outside it, and the opencode adapter pre-approves only `lab_record/`, `workspace/output/`, `workspace/tmp/` and `tests/baseline/`. |
| `allowed-scope.read-only` | Paths that need an explicit warning. |
| `allowed-scope.budget` | Caps on `sessions` and `gpu-hours`. The agent stops and reports when either is reached. |
| `icon.source-dir` | An existing ICON checkout; relative paths start here. The harness never clones. |
| `icon.branch` | The branch the checkout must be on. Work is committed to `agent/<name>`. |
| `icon.build-dir` | Where builds, venv and experiments go; empty means `<source-dir>/experiments`. Ending it in `{series}` gives one directory per iteration (`baseline`, `increment_build1`, ...); `icon build --new` allocates the next, `--env NAME` selects one. |
| `icon.experiment` | mkexp config name (e.g. `cpl_r2b4_gb10`) or path, used for baseline and verification runs. |
| `git` | Identity for the agent's commits in both repositories. It only commits, never pushes, never adds a co-author trailer. |
| `tmp` | Scratch location, default `workspace/tmp`. `persist: "no"` lets `harness session end --task-complete` empty it. |
| `run.path` | Where `runs.csv` and `runs/<run_id>/` go, default `lab_record/`. |
| `output.target-repo` | Where `harness artifact emit` writes the session artifact, default `workspace/output`. Point it at the repository where the implementation lives so the artifact (lab record, deliverables, `provenance.json`) lands next to the work and the user decides whether to commit it. |
| `run-gate` | Optional. `icon run` waits for an idle machine before starting: `enabled` (default `true`; `icon run --no-gate` skips it for one run), `max-load` (1-minute load, 1.5), `max-gpu-pct` (5, GPU runs only), `checks` (3 in a row), `interval-s` (10), `timeout-s` (1800, then the run starts and is marked), `max-foreign-cores` (1.0: CPU cores of other users during a run above which its timing is not comparable). |
| `run.timeout-s` / `build.timeout-s` | Optional wall-clock limit for a job. When it expires the process group is killed and the job is recorded failed, so a hung ICON run or build cannot hold the machine lock. Absent or `0` disables. |
| `verify.max-slowdown-pct` | How much slower than the reference `icon verify` tolerates before a run fails (default 3). A check against `--ref` or `--baseline` is a speed claim: the slowdown gate and the timing checks apply, and `--no-strict-timing` relaxes the latter. |

## Where things are

`AGENTS.md` is the reference: layout, hard rules, session protocol, every
tool, how the boilerplate and its instances stay in step, and what each
runtime (Claude Code, opencode, API) gets. Agents load it on
their own; it reads fine for humans too.

## Third-party content

Six skills are adapted from [umputun/cc-thingz](https://github.com/umputun/cc-thingz)
(MIT); see `skills/LICENSE-cc-thingz.txt`. The ICON build and run scripts
under `tools/build_and_run_icon/` carry ICON's BSD-3-Clause header.

[ICON](https://www.icon-model.org/) is an open-source climate model
