# State
Task: harness opencode adapter fix (deviation from sdpd-tune)
Updated: 2026-10-27T21:15Z

## Status
Implemented and reviewed. tools/harness/policy.py generates a self-contained .opencode/opencode.json with model, default_agent, agent block, and providers block. The build agent prompt is AGENTS.md. Redundant top-level permission removed; read-only subagents no longer have `opencode run`; shell metacharacters are denied; `_opencode_patterns('git * push *')` emits exact and trailing-wildcard forms. Env-var overrides, shell-meta denies, pattern expansion, and stub YAML validity are tested. Generated adapters in sync; all 54 tests pass.

## Next step
User review. Decide whether to remove/rename the global ~/.config/opencode/opencode.jsonc for full isolation, then return to sdpd-tune.

## Open questions
- Should the global opencode config be removed now, or kept as a fallback for models not used by the harness?
- Should HARNESS_OPENCODE_* env vars be documented in a startup wrapper or just in AGENTS.md?

## Needs human
- none

## Runs of note
- none
