# ICON long-horizon harness

Agentic work on the ICON climate model that outlasts a single context
window: the task is a file (`solve.json`), the memory is a lab record in
git, every build and run is registered with its provenance and measured,
and the rules that keep an autonomous agent safe are enforced by the
runtime, not only written down. Any ICON configuration (atmosphere, ocean,
land, coupled) from icon-2026.10 on, on one machine without a scheduler:
a GB10 (DGX Spark) with NVHPC, GPU atmosphere and CPU ocean, or an Ubuntu
24.04 container with GCC and OpenMPI, CPU only
(`tools/build_and_run_icon/machines/`). Claude Code and opencode both run
it.

> [!WARNING]
> **Use agents at your own risk, and only after you know your system.**
> This harness lets an AI agent run for hours with little supervision: it
> executes shell commands, edits files, builds and runs code, and uses the
> network your machine gives it. The guard rails described here (allowed
> write scope, denied commands, no `sudo`, no `git push`) reduce the damage
> a mistaken agent can do; they are not a sandbox and do not make an agent
> safe on a machine you do not understand. Before a session, know what the
> agent's user account can read, write and reach (credentials, SSH keys,
> tokens in the environment, mounted data, shared file systems, other users'
> jobs), run it in a container or a dedicated account where you can, and
> review what it did before you keep or push any of it. The software is
> provided as is, without warranty of any kind; see [LICENSE](LICENSE).

## Where to keep the agent's own keys

Claude Code and opencode need a credential to reach their model. Keep it
where the agent's shell does not see it:

- **Log in, do not export a key.** `claude auth login` stores the login in
  the macOS Keychain, or in `~/.claude/.credentials.json` (mode 0600) on
  Linux. `opencode auth login` stores it in opencode's database
  (`~/.local/share/opencode/opencode.db`; `auth.json` in older versions;
  `opencode debug paths db` prints the path). The guard denies the agent's
  tools and shell commands any read of these files.
- **Keep keys out of the environment the agent starts in.** Every shell
  command the agent runs inherits it. Do not put `ANTHROPIC_API_KEY`,
  `CLAUDE_CODE_OAUTH_TOKEN` or a provider key in `~/.bashrc`, `.env` or
  `pixi.toml`. If you must use a key, set it only on the command that
  starts the agent, or fetch it with Claude Code's `apiKeyHelper`.
- **For no read access at all**, run the agent as its own user or in a
  container, with the credential outside it: a login owned by another
  user, or a proxy on the host that adds the key, with `ANTHROPIC_BASE_URL`
  pointing at it. The guard stops the obvious read; an agent that runs an
  interpreter as the same user can still read anything that user can
  ([docs/security.md](docs/security.md)).

`GH_TOKEN` for the issue workflow is the exception: the CLIs need it in
the agent's environment, so give a fine-grained token for one repository's
issues and nothing more.

This repository is a **template**. You clone it, turn the clone into an
*instance*, run sessions on one task, and emit each session's work as an
**artifact** you decide whether to keep. The template never accumulates
task state.

## Workflow

![One example task, from a fresh clone to the emitted session artifact](docs/demo/harness-demo.gif)

The demo runs every command for real on a throwaway clone; ICON itself is
not built or run. Re-render it after the CLIs change with
`vhs docs/demo/harness-demo.tape`.

```bash
git clone https://github.com/stibrew/agenticon-harness my-task && cd my-task
./agenticon init                  # solve.json, lab_record/ (gitignored instance files)
$EDITOR solve.json                # the task, or the GitHub issues that hold it; scope; icon.*
claude                            # or opencode; both read AGENTS.md
```

That is all a session needs. The first session writes the definition-of-done
checklist (`lab_record/dod.md`) from `solve.json`. The runtime settings for
Claude Code and opencode are committed; run `./agenticon sync` only after
changing `tools/harness/policy.py` or a `HARNESS_OPENCODE_*` variable (the
opencode model and endpoint).

`./agenticon <command>` is short for `tools/bin/harness <command>`. The
agent works through the two CLIs, which also work with no agent:

```bash
tools/bin/icon build              # detached; --wait to block
tools/bin/icon experiment cpl_r2b4
tools/bin/icon run cpl_r2b4_gb10 --change baseline
tools/bin/icon status
tools/bin/icon verify <run id> --set-baseline
```

`icon verify` against a reference is also a **speed claim**: the run fails
if its time loop is slower than the reference's beyond
`verify.max-slowdown-pct` (default 3), or if the timing is not comparable.

Commits are local and path-scoped (`harness commit`; `--repo icon` before a
run, so the run names its exact source). **Push yourself**: the agent never
pushes and never runs `sudo`. At the end of a session,
`harness session end --outcome "..." --emit-artifact` writes
`harness-artifacts/<task>/<session>/` (solve.json, lab record,
deliverables, `provenance.json` with harness version and commit, run and
build ids, ICON commit) into `output.target-repo`; commit it there if you
want it kept.

## Three kinds of file

| Kind | Lives in | Committed where |
|---|---|---|
| **Template** | `AGENTS.md`, `README.md`, `LICENSE`, `agenticon`, `skills/`, `agents/`, `tools/`, `tests/` (except baselines), `docs/`, `pixi.toml`/`pixi.lock`, the adapters | the boilerplate repository; instances get it through `harness upgrade`, which you run yourself from a terminal (it asks you to confirm and refuses inside an agent session) |
| **Instance** | `solve.json`, `lab_record/`, `session_stats.csv`, `tests/baseline/`, `workspace/output/`, `workspace/hints/` | never in the boilerplate; emitted as an artifact |
| **Ephemeral** | `.harness/`, `workspace/tmp/`, `workspace/runtime/`, `workspace/repo/`, run output | never |

A task session must not edit the template (hard rule 3 in `AGENTS.md`); a
fix is the human's to make. To work on the harness itself, name the paths
in `allowed-scope.write`. A verify pass from a harness with
uncommitted template changes is never evidence.

## Environment (pixi)

```bash
pixi install        # python 3.12, numpy, xarray, zarr, netCDF4, PyYAML from pixi.lock
pixi run test       # the full unittest suite, no skips
pixi run sync       # adapter-drift check; sync-write rewrites them
```

The compilers, MPI and ICON's libraries come from the machine (the NVHPC
container, or apt on Ubuntu); each machine's README lists them.
`pixi install --locked` fails when the lock is stale; `harness init` warns.

## solve.json

A task is given in one of two ways, never both: described in `solve.json`,
or as GitHub issues that `solve.json` points at. Either way the file holds
what a good issue holds (what, why, how, done when) plus where the agent
may work.

**Described in `solve.json`** (what `harness init` writes):

```json
{
    "name": "",
    "goal": "",
    "background": "",
    "description": "",
    "hints": "",
    "definition-of-done": [],
    "allowed-scope": {"write": [], "unattended": {"max-sessions": null, "max-gpu-hours": null}},
    "icon": {
        "source-dir": "./workspace/repo/icon",
        "build-dir": "./workspace/runtime/build",
        "machine": "gcc",
        "experiment": ""
    },
    "git": {"user-name": "", "user-email": ""}
}
```

**From GitHub issues**: replace `goal`, `background`, `description`,
`hints` and `definition-of-done` with the issue numbers. The issue text is the task and
its checklist is the definition of done (the `github` row below has the
details). The harness reads the issues through the GitHub REST API: export
`GH_TOKEN` (or `GITHUB_TOKEN`) before you start the agent, with read access
to the repository's issues and pull requests, and write access to issues if
the agent should comment or open follow-ups. A public repository reads
without a token, within GitHub's anonymous rate limit. GitHub Enterprise
works by pointing `HARNESS_GITHUB_API` at its API root. GitLab issues,
hosted or self-hosted, are not supported: describe the task in `solve.json`
instead.

```json
{
    "name": "",
    "github": {"repo": "owner/name", "issues": [12]},
    "allowed-scope": {"write": [], "unattended": {"max-sessions": null, "max-gpu-hours": null}},
    "icon": {"...": "as above"},
    "git": {"user-name": "", "user-email": ""}
}
```

Every other field below is optional and has the default the table names;
add one only when the task needs it. Set `unattended` before you leave the
agent working on its own.

| Field | Meaning |
|---|---|
| `name` | Short slug. Prefixes run ids and, when `icon.branch` is empty, names the ICON work branch. |
| `goal` | One sentence: what must be true when the task is done. |
| `background` | Why the task exists: prior work, known failures, what has been ruled out. |
| `description` | What to do, concrete enough for a fresh agent with no memory of any earlier conversation. |
| `hints` | A starting point that complements the background: where to look first, what to try, what to avoid, and what you put under `workspace/hints/` for the agent. That directory takes unstructured material (a reproducer, log files, a crash dump, a plot); the agent reads it and does not write there. |
| `references` | Optional. Papers, issues, docs, paths. One entry per item. |
| `definition-of-done` | Checks that must pass, one per entry. Mirrored as boxes in `lab_record/dod.md`; `harness session end --task-complete` refuses while any is unticked. An entry is a string, or `{"item": "...", "evidence": {...}}` (or a list of requirements): `kind` (`run`, `compare`, or a kind an extension records), `exp`, `against` (`baseline`, `ref`), `env`, `subject` (glob), `min`. A ticked structured item must cite canonical ledger passes that match. |
| `github` | Optional. The work comes from GitHub issues. `{"repo": "owner/name", "issues": [12]}` (or `"issues": 12`): the session start prints each issue as the task, and its checklist is the definition of done: every `- [ ] text` line is an item, `<!-- dod-evidence: {...} -->` on the line gives it structured evidence, a fenced `dod-evidence` block adds an item for the issue as a whole (an issue with neither is one item). Needs `GH_TOKEN`/`GITHUB_TOKEN`; the agent may comment on these issues and open new ones in `repo` (`harness issue`). The work is done only through merged PRs that close the issues: `harness pr prepare [--issue N | --packet NAME]` commits deliverables (each `workspace/output/reports/issue-N/` with its `report.md`, plus declared code) on a branch from `pr.base` in `output.target-repo` (a clone of `repo`); the human pushes and opens the PR. `"packets": {"p1": {"issues": [14, 16], "paths": ["target_ocean_model/ocean"], "branch": "ocean-port-cp2", "checkout": "<worktree>"}}` makes one PR per packet with the code from its own work branch (default `output.work-branch`), committed with `harness commit --repo target --branch ocean-port-cp2`. `"pr": {"base": "main", "paths": [...], "required": [...]}`: `base` (default `main`) is the branch PRs start from and open against; `paths` the code the plain and `--issue` PRs carry; `required` globs that must exist in the local session artifact (default STATE.md, log.md, plan.md, dod.md, the ledger and provenance.json). |
| `allowed-scope.write` | Paths (in the ICON tree and the harness) the agent may change. Everything else in the repository is read-only; the system `/tmp` and `/var/tmp` are writable. Enforced: the Claude Code `PreToolUse` hook denies an Edit/Write — and a shell command that writes (redirection, `cp`, `mv`, `rm`, `sed -i`, ...) — outside it; the opencode adapter pre-approves only `lab_record/`, `workspace/output/`, `workspace/tmp/` and `tests/baseline/`. |
| `allowed-scope.unattended` | The one cap: how much the agent may do between two messages from you, counted in work, not in hours you are away. `max-sessions`: agent sessions started since your last message (a Claude Code session starts when `claude` starts or resumes and ends when it exits; a compaction is not a new one). `max-gpu-hours`: wall-clock hours of GPU runs since your last message. Once either is reached, the Claude Code hook denies every tool call except writing `lab_record/*.md`, so the agent saves its state and stops; your next message restarts the count. A script that restarts the agent in a loop (`claude -p`) sets `AGENTICON_AUTOPILOT=1`, so its prompts do not count as yours. `null` or 0 is no cap. opencode has no hooks: there only `icon run` checks `max-gpu-hours`, over the whole task. |
| `icon.source-dir` | An existing ICON checkout; relative paths start here. The harness never clones. |
| `icon.branch` | The branch the checkout must be on, used as-is (no `agent/` prefix). If empty, defaults to `name`. The harness checks it and warns; it never creates or switches branches. |
| `icon.build-dir` | Parent of the named build environments (builds, venv, experiments); empty means `<source-dir>/experiments` only. |
| `icon.env` | The build environment in use, default `baseline`; `--env NAME` on `icon build/experiment/run` picks another. |
| `icon.machine` | Machine profile in `tools/build_and_run_icon/machines/`: `gcc` (the generic profile: Ubuntu, GCC and OpenMPI, CPU only; the default) or `gb10` (DGX Spark, NVHPC, GPU atmosphere). |
| `icon.component` | `atmo`, `ocean` or `land`: whose time loop is the run's `timer_loop_s`. Empty: the atmosphere if it ran. |
| `icon.input-root` | Root of ICON's input pool (grids, forcing, restarts) in the `/pool/data` layout; default `$ICON_INPUT_ROOT`, else `/pool/data`. |
| `icon.experiment` | Config name in `tools/build_and_run_icon/experiments` (e.g. `cpl_r2b4`) or a path, used for baseline and verification runs. The experiment id is `<name>_<machine>`. |
| `git` | Identity for the agent's commits in both repositories. It only commits, never pushes, never adds a co-author trailer. |
| `tmp` | The agent's scratch directory, which `TMPDIR` points at, so scratch stays with the task. A path; default `workspace/tmp`, which `harness session end --task-complete` empties. A directory outside the harness is never emptied. |
| `run.path` | Where `runs.csv` and `runs/<run_id>/` go, default `lab_record/`. |
| `output.target-repo` | Where `harness artifact emit` writes the session artifact, default `workspace/output`. Point it at the repository where the implementation lives. |
| `output.work-branch` | Optional. The branch of `output.target-repo` that code living in that repository is committed on (`harness commit --repo target`); `harness pr prepare` copies the declared code paths from it onto each PR branch. Created by the human; the harness only checks it. |
| `run-gate` | Optional. `max-foreign-cores` (1.0: CPU cores of other users during a run above which its timing is not comparable), `lock-wait-s` (7200: how long a run or build started while another job holds the machine lock queues for it before it fails). |
| `run.timeout-s` / `build.timeout-s` | Optional wall-clock limit for a job. When it expires the process group is killed and the job is recorded failed, so a hung ICON run or build cannot hold the machine lock. Absent or `0` disables. |
| `verify.max-slowdown-pct` | How much slower than the reference `icon verify` tolerates before a run fails (default 3). A check against `--ref` or `--baseline` is a speed claim: the slowdown gate and the timing checks apply, and `--no-strict-timing` relaxes the latter. |
| `verify.reference-env` | Build environment the reference implementation runs from (e.g. `baseline`). `--set-baseline` refuses runs from any other; unset, `reference provenance` warns. |
| `verify.namelist-allow` | fnmatch patterns over `<file>:<group>.<key>` of namelist keys that may differ from the reference (e.g. `NAMELIST_oce:parallel_nml.*`). Any other difference fails. |
| `verify.physics` | Physics invariants checked on every run; unset, the presets of the components that ran. `"ocean"` (bounds on to, so, sea ice; salt and volume drift against the reference), `"atmosphere"` (bounds on ta, tas, ts, pres_sfc, humidity, clouds), a list of rules (`var`, `min`, `max`, `max-rel-drift`, `match-ref-drift`, `optional`), or a map from EXP_ID patterns to either (`{"oce_omip_*": "ocean", "oce_div_*": []}`; first match wins, no match means no rules). |
| `verify.manual-tolerance-ok` | `true` when the human accepts baseline tolerances set by hand (`--rtol/--atol` at `--set-baseline`); otherwise they fail. Ensemble-derived tolerances (`--tolerance-from`) need no approval. |
| `verify.dod-evidence` | `"required"`: every ticked `dod.md` item cites a canonical ledger pass (`(evidence: V-...)`). Default `"optional"`: cited ids are checked, uncited ticks pass. |
| `verify.replaces-fortran` | Optional. Build-record flag keys of a sub-build that replaces part of ICON's Fortran (e.g. `"C++ externals/ocean_cpp"`), so their flags are not compared with the reference's. |
| `drift` | Optional loop detection (`tools/harness/drift.py`, `harness drift`). `max-repeats` (default 3): failures in a row of the same verification (per experiment and reference), run, comparison or (with the `port` extension) quality gate, or of a build with the same first error, that open a loop; a check loosened after it failed opens one at once. An open loop refuses `icon build` and `icon run` of that experiment until a review from a fresh context is filed. `review-command`: argv of the reviewer the harness runs in a separate process, `{prompt}` replaced by a one-line prompt and `{brief}` by the brief's path, e.g. `["opencode", "run", "--agent", "dead-end-review", "{prompt}"]` (the default when opencode is installed and the session is not Claude Code); `review-timeout-s` (1800). Under Claude Code without a command, the `dead-end-review` subagent's answer is taken from the session transcript. `manual-review`: `true` lets `harness drift resolve LOOP --review FILE` file a hand-written review. `acknowledged`: loop ids whose `NEEDS-HUMAN` verdict you have answered; until a loop is listed, its stream stays blocked. A review names its root-cause frameworks (Kepner-Tregoe and 5 Whys at least), carries evidence on every step and gives one next step; if the stream loops again before it passes, the next review is a handover (a one-page executive summary and a report of at most three pages) and every build and run stops until you acknowledge it. |

`AGENTS.md` is the full reference: hard rules, session protocol, the
commands and the skills. `docs/security.md` describes the guardrails for
unattended sessions and what they do not cover.

## Extensions

Work that only some tasks need lives in `extensions/<name>/` and is off
until `solve.json` names it: `"extensions": ["port"]`. An enabled extension
adds its skills (linked into `skills/` at session start) and its CLI
commands; its `README.md` lists what it adds and the `solve.json` keys it
reads.

| Extension | Adds |
|---|---|
| `port` | Verified ports of ICON Fortran to C++: the `port-verification` skill, `icon portmap`, `icon quality`, `solve.json` `quality` and `port.excluded-approved`. |

## Third-party content

`writing-style`, `debugging` and parts of `lab-record` are adapted from
[umputun/cc-thingz](https://github.com/umputun/cc-thingz) (MIT); see
`skills/LICENSE-cc-thingz.txt`. The specification references under
`skills/{openacc,openmp,mpi,fortran,modern-cpp}/reference/` are adapted from
[szaghi/claude-skills-hpc](https://github.com/szaghi/claude-skills-hpc)
(CC BY 4.0); see `skills/LICENSE-claude-skills-hpc.txt` for the changes
made. `planning` and `programming-style-guide` merge material from
[mattpocock/skills](https://github.com/mattpocock/skills) (MIT, see
`skills/LICENSE-mattpocock-skills.txt`) and
[B4san/AC-framework](https://github.com/B4san/AC-framework) (MIT, see
`skills/LICENSE-ac-framework.txt`), rewritten for both runtimes. The ICON build and run scripts under
`tools/build_and_run_icon/` carry ICON's BSD-3-Clause header. Third-party
material keeps its own license; where a `NOTICE` file under
`skills/*/reference/` says "see repository LICENSE", it means the upstream
claude-skills-hpc repository (CC BY 4.0), not this repository's `LICENSE`.

[ICON](https://www.icon-model.org/) is an open-source climate model. This
harness is not affiliated with or endorsed by the ICON partners.

## License

BSD 3-Clause, see [LICENSE](LICENSE), except for the third-party content
listed above.
