# State
Task: harness hardening + drift analysis + sglang-leonardo endpoints (deviation from sdpd-tune)
Updated: 2026-10-28T12:55Z

## Status
Harness hardening from earlier sessions is committed. This session added:
- The long-horizon quality-drift analysis (log.md 12:20Z, D1-D10) and its sglang-kimi review (12:40Z). Kimi confirmed D1-D4, D7, D8, D10; corrected D5 (path is tools/harness/timers.py; first report, not earlier), D6 (accessibility, not retention), D9 (overstated); and added R2-R12. Strongest new finding: R8, allowed-scope.write is enforced by nothing. Full text in log.md.
- Two adapter bugs that had to be fixed for any opencode session to run: D11 the plural `providers` key (this build wants `provider`), D12 the default baseURL `0.0.0.0:18080` does not resolve (host.docker.internal does). The API key is now an `{env:...}` reference, so no secret is in the tracked adapter.
- The human then added the sglang-leonardo provider (port 18081, models glm-4.7 and qwen3.8-flash-next) with per-provider API keys; policy.py carries DEFAULT_OPENCODE_PROVIDERS.
Evidence: full suite 108 tests OK, 3 skipped; harness sync --check clean; opencode debug config resolves.

## Next step
Choose which drift mechanism to fix first. The reviewer's top three: D2+D3 (make correctness gating the default), D1 (enforce the solve.json budget), D6+D11 (evidence accessible and self-checking). Then return to the sdpd-tune ICON task in solve.json.

## Open questions
- Which drift fix first: D1 budget enforcement, D2 a configurable SDPD regression threshold, R8 an allowed-scope write guard, D6 a larger log tail, D11 a schema check in sync --check?
- Should provider defaults move entirely to env vars so new endpoints do not need policy.py edits?
- Should sync --check validate the generated config against the opencode binary schema, not just compare to policy.py? (Same as D11.)

## Needs human
- none

## Runs of note
- none (no ICON runs; harness code only)
