# Plan: harness hardening against model-serving stalls
Definition of done (this session's task, from the user request): the harness
no longer lets a stall or drop of the served LLM wedge a job — an unstable
model must not hold the machine lock, must not silently lose a session, and
must not leave a half-recorded job. Each task below ends in a test.

Source: two independent reviews, synthesised in lab_record/log.md
[learned] 2026-10-28T10:05Z; Kimi report at workspace/tmp/review/kimi-review.log.

[deviation] solve.json (the sdpd-tune ICON task) is not the target of this
work; its allowed-scope.write covers only tools/build_and_run_icon/gb10-hybrid.
The user asked directly to harden the harness, so the write set is
tools/harness/, tests/ and the generated adapters. Logged in lab_record/log.md
as a [deviation] before any file is changed.

### Task 1: Bound the model request in the runtime adapters (F1, F5)
- [x] policy.py: read HARNESS_OPENCODE_TIMEOUT_MS, HARNESS_OPENCODE_HEADER_TIMEOUT_MS,
      HARNESS_OPENCODE_CHUNK_TIMEOUT_MS and HARNESS_OPENCODE_MAX_RETRIES into
      provider options with conservative defaults; keep unset env vars out of
      the emitted options.
- [x] Document the new env vars next to the existing OPENCODE_* block.
- [x] Bound subagent iteration too: emit a `steps` limit in the generated
      read-only subagent stubs (explore, plan, critic) and in the agent block.
- [x] tests/test_adapters.py: config carries the timeout keys; env overrides
      are honoured; defaults present without env; maxRetries omitted when unset.
- [x] Verification: `python3 -m unittest tests.test_adapters` — 17 tests, OK.

### Task 2: Make foreground jobs lock-safe and bounded (F2, F9)
- [x] icon.py: SIGTERM/SIGINT handlers in execute_build/execute_run. The
      handler releases the lock itself and kills the child process group, then
      exits — it does not rely on a clean exception path through
      subprocess.wait.
- [x] icon.py: `_job_timeout` from solve.json <kind>.timeout-s; on expiry the
      process group is killed (SIGTERM then SIGKILL) and the job is failed.
- [x] cli.py: `icon build` detaches by default; `--wait` runs it foreground.
- [x] tests/test_icon_lifecycle.py: signal handler releases the lock; a
      timeout kills a TERM-ignoring group within a bounded time; exit code and
      `_job_timeout` parsing.
- [x] Verification: `python3 -m unittest tests.test_icon_lifecycle` — OK.

### Task 3: Reap live-but-hung lock holders (F3)
- [x] lock.py: mtime heartbeat + STALE_AFTER_S; `status()` drops a holder with
      a dead pid or a heartbeat older than the threshold; `acquire()` uses the
      same rule.
- [x] icon.py: Heartbeat thread touches the lock every 15 s while a job runs.
- [x] Lock tests live in tests/test_icon_lifecycle.py (not a new test_lock.py):
      old heartbeat reclaimed, fresh kept, dead pid reclaimed.
- [x] Verification: `python3 -m unittest tests.test_icon_lifecycle` — OK.

### Task 4: Detect and finalise stalled sessions (F4, F8)
- [x] session.py: heartbeat field in session.json, updated from the
      UserPromptSubmit and PreToolUse hooks.
- [x] session.py/cli.py: `harness session reconcile` — marks a session with no
      outcome and an old heartbeat interrupted, reaps a stale lock, lists
      still-running detached jobs. Idempotent.
- [x] hooks.py: reconcile runs at SessionStart; non-blocking, reads only
      session.json, the lock and the job registry.
- [x] tests/test_hooks.py: heartbeat updates; live session untouched; dead
      session marked interrupted; idempotent; stale lock reported; SessionStart
      reconciles the previous session.
- [x] Verification: `python3 -m unittest tests.test_hooks` — 16 tests, OK.

### Task 5: Bound the SessionEnd transcript parse (F6)
- [x] stats.py: `_read_transcript_tail` caps transcript_usage to the trailing
      HARNESS_TRANSCRIPT_TAIL_BYTES (default 32 MB), cutting at a line edge.
- [x] tests/test_hooks.py TranscriptTailTest: tail totals; cap excludes the
      head; missing transcript is zero.
- [x] Verification: `python3 -m unittest tests.test_hooks` — OK.

### Task 6: Report stalled/lost jobs honestly (F7, spawn weakness)
- [x] icon.py: job_status keeps a job running while the machine lock names it
      or its process group still has a live member; otherwise stale.
- [x] icon.py: spawn() returns started=False and a failed status when the
      runner exits before writing a status; cli.py reports the runner log.
- [x] tests/test_icon_lifecycle.py JobStatusTest: alive, dead, live lock
      holder, finished.
- [x] Verification: full suite below.

### Task 7: Whole-suite check and review
- [x] Resolved the stranded hand edit: `harness sync` regenerated
      .opencode/opencode.json from policy.py (hand-added host.docker.internal
      baseURL, apiKey and second model discarded; policy.py is the source of
      truth per AGENTS.md). See STATE.md "Open questions".
- [x] Made compare.py import numpy lazily, so the harness/icon CLIs load and
      run without the scientific stack (they were unusable without numpy, which
      is not installed here). test_verify skips cleanly instead of erroring.
- [x] Full suite: 98 tests, OK, 3 skipped (PyYAML; 2 numpy-dependent).
- [x] `tools/bin/harness sync --check`: adapters match the policy.
- [x] plan-review agent checked the finished work; NEEDS REVISION on three
      points, all fixed: (1) `_run_command` now wires the live proc into the
      signal handler's holder and a test kills the child group; (2) `spawn`'s
      `started=False` path has tests (`_spawn_failure` + a real runner);
      (3) the `icon build` detach-by-default change is documented in the
      icon-workflow skill and README.
- [x] Re-review: two more real findings fixed — `execute_build` passed `None`
      instead of the holder to `_run_command` (build children were not killed
      on a signal), and README needed the detach note. Verdict: APPROVED.
- [x] Verification: full suite 99 tests OK, 3 skipped; sync --check clean.

### Task 8: Let the opencode verifier stub run its own procedure (follow-up)
- [x] Missing defect: the opencode verifier/plan-review stubs denied
      `tools/bin/icon status` and `tools/bin/icon verify`, which agents/verifier.md
      step 2 requires; the verifier returned INCONCLUSIVE this session for that
      reason.
- [x] Added the read-only harness reads to READONLY_ALLOWED_COMMANDS
      (icon status/verify, ./tools/bin forms, harness session status); build,
      run, experiment and commit stay denied.
- [x] tests: verifier stub allows icon verify/status; build/run/commit absent.
- [x] Corrected and renamed the inaccurate feedback file.
- [x] Verification: full suite 101 tests OK, 3 skipped; sync --check clean.

### Task 9: Close the two deadlock pockets that can bite now
- [x] icon.py execute_run: heartbeat now starts before `_gate`, so a gate wait
      longer than STALE_AFTER_S cannot let another process reclaim the lock.
- [x] Kept the acquire before the gate (the heartbeat through the wait is the
      fix); `Heartbeat` now resolves its interval at construction so the value
      is tunable. [decision] in log.md.
- [x] icon.py: `gate = {}` bound before the try, so an exception before `_gate`
      returns cannot raise UnboundLocalError in the summary build.
- [x] Extracted `_record_run`; execute_run wraps it and, if bookkeeping itself
      fails, marks the job failed rather than losing it silently.
- [x] tests: test_gate_wait_keeps_the_lock_fresh (heartbeat beats through a
      wait far longer than the stale threshold); test_raising_gate_still_records_the_run
      (summary + runs.csv row with status failed).
- [x] plan-review APPROVED, with two follow-ups applied: the pre-gate except
      now catches any Exception (not only HarnessError) so an early I/O error
      still records the run; the gate test asserts the lock owner. The residual
      SIGKILL-during-bookkeeping case is filed as backlog.
- [x] Verification: full suite 104 tests OK, 3 skipped; sync --check clean.

### Task 10: Record the deferred pockets
- [x] lab_record/backlog/stop-gate-escape-needs-runtime-flag.md (B).
- [x] lab_record/backlog/wait-idle-cannot-be-cancelled.md (D).
- [x] [learned] entry in log.md with all four pockets and evidence.
- [x] Verification: backlog files present; log entry dated.

### Task 11: Fix the six quality-drift mechanisms (D2, D3, D4, R8, D6, D11)
From the reviewed drift analysis (log.md 12:20Z and 12:40Z).
- [x] D2: runcheck._sdpd_check fails a run slower than the reference beyond
      `verify.max-slowdown-pct` (default 3); `--max-slowdown` overrides.
- [x] D3: a comparison against --ref/--baseline is a speed claim; timing
      warnings fail it by default, `--no-strict-timing` relaxes; no reference
      stays a warning.
- [x] D4: tools/harness/dod.py + `harness dod init|show` + lab_record/dod.md;
      `session end --task-complete` refuses while any DoD box is unticked.
- [x] R8: guard.check_write denies an Edit/Write outside allowed-scope.write
      and the always-writable dirs; wired into hooks.pre_tool_use; the Claude
      Code PreToolUse matcher includes the file tools; opencode gets edit/write
      permissions (default ask, safe dirs allowed).
- [x] D6: session context shows 8 log entries plus a dedicated earlier
      decisions/deviations/dead-ends/needs-human block and the DoD summary.
- [x] D11: policy.validate runs opencode on the generated config and
      JSON-parses both adapters; `harness sync --check` fails on an invalid
      adapter, not only on drift from policy.py.
- [x] Tests: tests/test_dod.py (new), and additions to test_machine, test_guard,
      test_hooks, test_adapters.
- [x] plan-review APPROVED; two coverage additions applied (solve.json
      max-slowdown override; stronger D6 context assertions).
- [x] Docs: AGENTS.md verification standard and tools table; README
      verify.max-slowdown-pct and the write-scope note; icon-workflow skill.
- [x] Verification: full suite 129 tests OK, 3 skipped; sync --check clean and
      the runtime accepts the adapters.
