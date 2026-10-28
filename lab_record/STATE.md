# State
Task: harness hardening + drift fixes + sglang providers (deviation from sdpd-tune)
Updated: 2026-10-28T13:25Z

## Status
Harness hardening, the drift analysis (log.md 12:20Z D1-D10 and its sglang-kimi review 12:40Z) and the sglang-leonardo provider work are committed. This session then fixed the six drift mechanisms the user chose (plan.md Task 11):
- D2: a run slower than the reference beyond `verify.max-slowdown-pct` (default 3) now fails `icon verify`; `--max-slowdown` overrides.
- D3: any `--ref`/`--baseline` comparison is a speed claim, so timing warnings fail it by default; `--no-strict-timing` relaxes. No reference stays a warning.
- D4: `lab_record/dod.md` + `harness dod init|show`; `session end --task-complete` refuses while any definition-of-done box is unticked.
- R8: Edit/Write outside `allowed-scope.write` and the always-writable dirs is denied (Claude Code PreToolUse hook; opencode permissions default ask).
- D6: session context shows 8 log entries plus a block of earlier decisions/deviations/dead-ends/needs-human, and the DoD summary.
- D11: `harness sync --check` now runs opencode on the generated adapter and fails on an invalid config, not only on drift from policy.py.
Evidence: full suite 129 tests OK, 3 skipped; sync --check clean and the runtime accepts the adapters; plan-review APPROVE.

## Next step
Still open from the drift analysis: D1 (enforce the solve.json budget), and backlog B/D (stop-gate escape, wait_idle cancel). Otherwise return to the sdpd-tune ICON task in solve.json, or the new task1.json (hiopy-rust) if the human intends to switch tasks.

## Open questions
- D1 (budget enforcement: refuse `icon run`/`build` past the solve.json caps) was not in this batch; fix it next, or leave it honour-only?
- Should provider defaults move entirely to env vars so new endpoints do not need policy.py edits?
- opencode has no hooks, so its allowed-scope.write is prompt-gated, not pre-approved like Claude Code; acceptable, or add a wrapper?

## Needs human
- none

## Runs of note
- none (no ICON runs; harness code only)
