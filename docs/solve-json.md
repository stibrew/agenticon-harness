---
title: solve.json
nav_order: 7
---

# solve.json

The task file. `./agenticon init` writes the short form below; every other
field is optional and has a default.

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
    "allowed-scope": {"write": []},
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
    "allowed-scope": {"write": []},
    "icon": {"...": "as above"},
    "git": {"user-name": "", "user-email": ""}
}
```

Every other field below is optional and has the default the table names;
add one only when the task needs it.

| Field | Meaning |
|---|---|
| `name` | Short slug. Prefixes run ids and, when `icon.branch` is empty, names the ICON work branch. |
| `goal` | One sentence: what must be true when the task is done. |
| `background` | Why the task exists: prior work, known failures, what has been ruled out. |
| `description` | What to do, concrete enough for a fresh agent with no memory of any earlier conversation. |
| `hints` | A starting point that complements the background: where to look first, what to try, what to avoid, and what you put under `workspace/hints/` for the agent. That directory takes unstructured material (a reproducer, log files, a crash dump, a plot); the agent reads it and does not write there. |
| `references` | Optional. Papers, issues, docs, paths. One entry per item. |
| `definition-of-done` | Checks that must pass, one per entry. Mirrored as boxes in `lab_record/dod.md`; `harness session end --task-complete` refuses while any is unticked. An entry is a string, or `{"item": "...", "evidence": {...}}` (or a list of requirements): `kind` (`run`, `compare`, or a kind an extension records), `exp`, `against` (`baseline`, `ref`), `env`, `subject` (glob), `min`. A ticked structured item must cite canonical ledger passes that match. |
| `github` | Optional. The work comes from GitHub issues. `{"repo": "owner/name", "issues": [12]}` (or `"issues": 12`): the session start prints each issue as the task, and its checklist is the definition of done: every `- [ ] text` line is an item, `<!-- dod-evidence: {...} -->` on the line gives it structured evidence, a fenced `dod-evidence` block adds an item for the issue as a whole (an issue with neither is one item). Needs `GH_TOKEN`/`GITHUB_TOKEN`; the agent may comment on these issues and open new ones in `repo` (`harness issue`). The work is done only through merged PRs that close the issues: `harness pr prepare [--issue N | --packet NAME]` commits deliverables (each `workspace/output/reports/issue-N/` with its `report.md`, plus declared code) on a branch from `pr.base` in `output.target-repo` (a clone of `repo`); the human pushes and opens the PR. `"packets": {"p1": {"issues": [14, 16], "paths": ["target_ocean_model/ocean"], "branch": "ocean-port-cp2", "checkout": "<worktree>"}}` makes one PR per packet with the code from its own work branch (default `output.work-branch`), committed with `harness commit --repo target --branch ocean-port-cp2`. `"pr": {"base": "main", "paths": [...], "required": [...]}`: `base` (default `main`) is the branch PRs start from and open against; `paths` the code the plain and `--issue` PRs carry; `required` globs that must exist in the local session artifact (default STATE.md, log.md, plan.md, dod.md, the ledger and provenance.json); `"security-review": false` drops the check that a PR carrying code has a current `security-review.md` from the `security-reviewer` agent in its report folder (default on). |
| `allowed-scope.write` | Paths (in the ICON tree and the harness) the agent may change. Everything else in the repository is read-only; the system `/tmp` and `/var/tmp` are writable. Enforced: the Claude Code `PreToolUse` hook denies an Edit/Write — and a shell command that writes (redirection, `cp`, `mv`, `rm`, `sed -i`, ...) — outside it; the opencode adapter pre-approves only `lab_record/`, `workspace/output/`, `workspace/tmp/` and `tests/baseline/`. |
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
| `security.scan-allow` | Optional list of path globs the secret scan of `harness commit`, `harness pr prepare` and `harness security scan` skips: files you know hold look-alikes, not secrets. |
