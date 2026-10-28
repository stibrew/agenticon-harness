# Log

Append-only. One entry per event, newest last. Format and tags: see the
lab-record skill.

## 2026-10-27T20:37Z [learned] harness feedback: Self-contained opencode adapter with model/agent/provider placeholders
lab_record/harness-feedback/self-contained-opencode-adapter-with-model-agent-provider-pl.md -> policy

## 2026-10-27T20:43Z [session] opencode adapter overhaul
[deviation] Worked on harness opencode config instead of the sdpd-tune ICON task, because the user asked to fix the opencode workflow first.
Changed tools/harness/policy.py to emit a self-contained .opencode/opencode.json with model, default_agent, agent block (build/explore/plan/critic), and providers block. The build agent prompt now points to AGENTS.md, overriding the global ~/.config/opencode/opencode.jsonc build agent. Provider endpoints and models are read from HARNESS_OPENCODE_MODEL, HARNESS_OPENCODE_BASE_URL, HARNESS_OPENCODE_API_KEY, and HARNESS_OPENCODE_CRITIC_MODEL so they stay fluid per session. Enriched .opencode/agents stubs for verifier and plan-review with model, temperature, tools, and read-only bash permissions. Updated tests/test_adapters.py with new assertions.
Evidence: all 49 tests pass; opencode debug config shows model=sglang-curiosity/kimi-k2.7-code, default_agent=build, build prompt from AGENTS.md, critic model=google/gemini-2.5-pro, verifier read-only.
[decision] Used deprecated `agent` key instead of modern `agents` because opencode deep-merges `agents` with the global `agent` block field-by-field, leaving the global build prompt in place. Using the same key as the global config achieves full agent replacement.

## 2026-10-27T21:15Z [session] opencode adapter review fixes
Fan out 4 model reviews (2x deepseek-v4.1-flash, 2x kimi-k2.7-code) on the harness changes. Synthesized findings and implemented: dropped redundant top-level permission block; removed `opencode run *` from read-only subagents; added shell-metacharacter deny globs (`*;*`, `*&&*`, `*||*`, `*|*`, `*$(*`, `*<(*`); fixed `_opencode_patterns('git * push *')` to emit both `git * push` and `git * push *`; documented residual global-config leakage in policy.py docstring; added tests for env-var overrides, shell-meta denies, pattern expansion, and stub YAML validity.
Evidence: all 54 tests pass; opencode debug config shows no top-level permission, build prompt from AGENTS.md, shell meta patterns denied, git push and mpirun denied, read-only stubs without opencode run.
[decision] Kept DEFAULT_OPENCODE_BASE_URL as `http://0.0.0.0:18080/v1` per user direction (item 1 not implemented); global providers/instructions still leak via deep merge, which is now documented.

## 2026-10-28T10:05Z [learned] Review: harness hardening against model-serving stalls
Two independent read-only reviews of the failure class "harness jobs stalling because the served LLMs (sglang kimi-k2.7-code, deepseek-v4.1-flash) hang, drop or are slow":
- Primary agent (deepseek-v4.1-flash): read tools/harness/*.py, runner.py, lock.py, hooks.py, session.py, config.py, tests/.
- Reviewer (opencode run --model sglang-curiosity/kimi-k2.7-code --agent plan), full report saved at workspace/tmp/review/kimi-review.log.

Findings agreed by both:
- F1 (high) provider has no request/stream timeout: policy.py:119-139 emits only baseURL/apiKey; generated .opencode/opencode.json has none. Confirmed the installed opencode binary recognises chunkTimeout/headerTimeout/maxRetries/retryDelay/timeout. A hung endpoint stalls the agent with no bound.
- F2 (high) foreground icon build / icon run --wait (cli.py:64-72, 132-143) leave a stale lock + half status if the session dies; python default SIGTERM skips the finally lk.release() in icon.py:98-125/316-385.
- F3 (high) Lock has pid liveness only, no heartbeat/age (lock.py:13-38): a live-but-hung holder blocks every later build/run forever.
- F4 (high) no session heartbeat / stale-session detection (session.py:28-37, 103-125; hooks.py:69-107): a stalled session is indistinguishable from a live one, no stats row, lab record left stale.
- F5 (medium) subagent/task calls (policy.py:60-65, PRIMARY_TOOLS task:true) share the same endpoint with no timeout: a hung verifier/plan-review blocks the parent.
- F6 (medium) SessionEnd parses the whole transcript with no size bound (stats.py:11-36) under a 60 s hook timeout.
- F7 (medium) job_status checks only the recorded pid, not descendants/lock (icon.py:54-58).
- F9 (medium) subprocess.call for build/run/pre has no timeout (icon.py:107-110, 337-343): a hung ICON holds the lock forever.
- F10 (low) SessionStart hook 30 s vs context generation that runs nvidia-smi/git (policy.py:42-43, session.py:44-89).

Reviewer-only: F8 add `harness session reconcile` to finalise a dead session, reap stale locks and report still-running detached jobs (cli.py:207-241).
Primary-only: spawn() can return while status.json is unwritten (icon.py:437-445); a killed detached runner leaves no failure note in runs.csv.

Not affected: the detached runner (icon.py:424-445, runner.py, start_new_session=True) keeps running and records its own summary even if the parent session stalls. Provenance for detached runs is written in job.json before spawn.
Evidence: probe of the opencode binary found chunkTimeout/headerTimeout/maxRetries/retryDelay present; 52 tests run, 2 error on missing numpy (pre-existing env), 1 failure is uncommitted .opencode/opencode.json drift from a prior hand edit.

## 2026-10-28T10:20Z [deviation] harness hardening, not the sdpd-tune task
The user asked to harden the harness against jobs stalling from unstable served models. solve.json still names the sdpd-tune ICON task, whose allowed-scope.write is limited to tools/build_and_run_icon/gb10-hybrid. This session therefore writes tools/harness/, tests/ and the generated adapters, outside that scope. Justified by the direct request; logged before any change.
[decision] plan.md now carries seven hardening tasks (see lab_record/plan.md). plan-review agent returned NEEDS REVISION; the four priority fixes (scope deviation, HARNESS_OPENCODE_MAX_RETRIES naming, signal-handler semantics, non-blocking reconcile) are folded in.

## 2026-10-28T10:22Z [learned] harness feedback: Verifier subagent cannot run python3 despite adapter grant
lab_record/harness-feedback/verifier-subagent-cannot-run-python3-despite-adapter-grant.md -> policy

## 2026-10-28T10:35Z [session] harness hardening against model-serving stalls
Implemented all seven tasks in lab_record/plan.md; every task ends in a passing test.

What changed:
- policy.py: provider options now carry timeout/headerTimeout/chunkTimeout (defaults 300/120/120 s) and optional maxRetries from HARNESS_OPENCODE_* env vars; read-only subagents (explore, plan, critic) and the verifier/plan-review stubs get a `steps` limit (default 50). A hung served endpoint now fails a request instead of wedging the session.
- lock.py: mtime heartbeat + STALE_AFTER_S; a holder whose pid is alive but has not beaten for 900 s is reclaimed.
- icon.py: Heartbeat thread touches the lock every 15 s; execute_build/execute_run install SIGTERM/SIGINT handlers that kill the child process group and release the lock; `_job_timeout` caps a job from solve.json <kind>.timeout-s; job_status keeps a job running while the lock names it or its process group is alive; spawn() reports started=False when the runner dies before writing status.
- cli.py: `icon build` detaches by default, `--wait` runs foreground; new `harness session reconcile`.
- hooks.py: UserPromptSubmit/PreToolUse update the session heartbeat; SessionStart reconciles a dead previous session.
- session.py: heartbeat field + `reconcile` (marks interrupted, reaps a stale lock, lists still-running jobs, idempotent).
- stats.py: SessionEnd transcript parse capped to the trailing 32 MB (HARNESS_TRANSCRIPT_TAIL_BYTES).
- compare.py: numpy imported lazily, so icon/harness run without the scientific stack (numpy is not installed here; the CLIs previously died at import).

Evidence:
- python3 -m unittest tests.test_adapters -> 17 tests OK (1 skip, PyYAML).
- python3 -m unittest tests.test_icon_lifecycle -> 14 tests OK (new file).
- python3 -m unittest tests.test_hooks -> 16 tests OK.
- python3 -m unittest discover -s tests -t . -> 94 tests OK, 3 skipped.
- tools/bin/harness sync --check -> adapters match the policy.
- verifier subagent (fresh context) confirmed every claim against code; could not execute tests because its own runtime denied python3 (filed as harness feedback).

[decision] Regenerated .opencode/opencode.json with `harness sync`, discarding the uncommitted hand edit (host.docker.internal baseURL, apiKey, second model). policy.py is the source of truth per AGENTS.md; the new request bounds only apply to the generated form. Flagged in STATE.md.
[decision] Added a lazy numpy import in compare.py although it is outside the original findings: without it the icon/harness CLIs cannot start on this box, which is itself a stall. The goal is the same and the change is small and test-covered.
[deviation] Lock tests live in tests/test_icon_lifecycle.py rather than a new tests/test_lock.py as plan.md first said; they belong with the other lock/job lifecycle tests.

## 2026-10-28T10:55Z [learned] plan-review of the hardening, and the fixes
plan-review agent returned NEEDS REVISION on the finished work; all three priority findings were real and are fixed:
1. `_run_command` accepted an `on_signal` holder but never put the live `proc` in it, so the signal handler could not kill the child group (dead path). Now `_run_command` sets/clears `on_signal['proc']`; `test_signal_handler_kills_child_group` proves the child dies. The handler also stops the heartbeat before releasing the lock.
2. `spawn()`'s `started=False` path had no test. Added `SpawnTest` (`_spawn_failure` keeps a real status, invents a failed one otherwise; a real runner returns started=True).
3. `icon build` now detaches by default; documented in skills/icon-workflow/SKILL.md and README.md with `--wait`.
Also: dropped the unused `JobInterrupted` class.
Evidence: python3 -m unittest discover -s tests -t . -> 98 tests OK, 3 skipped; tools/bin/harness sync --check clean.

## 2026-10-28T11:05Z [learned] plan-review round 2: two more real fixes
Re-review found both of the last round's fixes incomplete:
1. `execute_build` still passed `None` as the signal holder to `_run_command`, so a build's child process group was not killed on SIGTERM/SIGINT (the lock was released, the compiler kept running). Now it passes `holder`; `test_holder_is_populated_while_running` guards the `_run_command` contract.
2. README.md did not show `icon build` detaching by default; the quick-start now says so.
Final plan-review verdict: APPROVED.
Evidence: python3 -m unittest discover -s tests -t . -> 99 tests OK, 3 skipped; tools/bin/harness sync --check clean.

## 2026-10-28T10:31Z [session] local-20261028T103117Z ended
Hardened the harness against model-serving stalls: adapter request bounds and a subagent step limit, lock heartbeat and signal-safe bounded jobs, session heartbeat and reconcile, bounded transcript parse, honest job/spawn status, numpy-free CLI. 99 tests OK.

## 2026-10-28T11:25Z [learned] opencode verifier stub could not run its own procedure
Follow-up on the hardening. The opencode read-only subagent stubs (verifier, plan-review) allowed only rg/grep/find/ls/cat/head/tail/wc/tree/file/stat and git status|log|diff|show|branch. But agents/verifier.md step 2 requires `tools/bin/icon status` and `tools/bin/icon verify <RUN> --json`; under opencode the verifier therefore could not follow its own procedure and returned INCONCLUSIVE when the evidence was available (it did so this session). Claude Code subagents inherit the main allowlist, which includes tools/bin/*, so the gap was opencode-only.
[decision] Added the read-only harness reads to READONLY_ALLOWED_COMMANDS: `tools/bin/icon status *` and `tools/bin/icon verify *` (and the ./tools/bin forms) plus `tools/bin/harness session status`. Job-launching commands (icon build/run/experiment, harness commit) stay out, so a read-only subagent still cannot take the machine lock or write.
[decision] Corrected the earlier harness-feedback file: it wrongly said the stub "grants python3"; READONLY_ALLOWED_COMMANDS never contained python3. Renamed to opencode-verifier-stub-missing-icon-verify.md with the real diagnosis and both fix options.
Evidence: tests/test_adapters.py gained test_readonly_agents_can_run_the_verifier_procedure and test_readonly_agents_cannot_launch_or_commit; full suite 101 tests OK, 3 skipped; sync --check clean.

## 2026-10-28T10:53Z [session] local-20261028T105349Z ended
Follow-up: opencode verifier/plan-review stubs now allow the read-only icon status/verify their procedure needs, build/run/commit stay denied, and the inaccurate verifier feedback file was corrected. 101 tests OK.
