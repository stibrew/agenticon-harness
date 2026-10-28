# State
Task: harness hardening + sglang-leonardo endpoints (deviation from sdpd-tune)
Updated: 2026-10-28T12:50Z

## Status
Harness hardening from earlier sessions is committed-ready in the working tree. This session added the sglang-leonardo provider to the opencode adapter generation in tools/harness/policy.py: known providers now include sglang-curiosity (port 18080, API key HARNESS_OPENCODE_API_KEY) and sglang-leonardo (port 18081, API key HARNESS_OPENCODE_SGLANG_LEONARDO_API_KEY), with selectable models glm-4.7 and qwen3.8-flash-next. HARNESS_OPENCODE_MODEL=sglang-leonardo/<model> switches provider; HARNESS_OPENCODE_BASE_URL overrides the active provider's endpoint.
Evidence: DEFAULT_OPENCODE_PROVIDERS in policy.py; tests/test_adapters.py adds test_opencode_config_includes_known_providers, test_opencode_sglang_leonardo_provider, test_opencode_model_can_select_sglang_leonardo; full suite 108 tests OK, 3 skipped; harness sync --check clean.

## Next step
Return to the sdpd-tune ICON task in solve.json (cpl_r2b4_gb10 throughput tuning), or continue with harness work if the user asks.

## Open questions
- Should provider defaults move entirely to env vars so new endpoints do not need policy.py edits?
- Should sync --check validate the generated config against the opencode binary schema, not just compare to policy.py?

## Needs human
- none

## Runs of note
- none (no ICON runs; harness code only)
