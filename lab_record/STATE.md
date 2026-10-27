# State
Task: harness opencode adapter fix (deviation from sdpd-tune)
Updated: 2026-10-27T20:43Z

## Status
Implemented. tools/harness/policy.py now generates a complete .opencode/opencode.json that overrides the global user config: model, default_agent, agent block with build/explore/plan/critic, and providers block. The build agent prompt points to AGENTS.md. verifier and plan-review stubs include model, temperature, tools, and read-only permissions. Generated adapters are in sync; all 49 tests pass.

## Next step
User review. If accepted, either remove/rename the global ~/.config/opencode/opencode.jsonc to eliminate provider leakage, or leave it since the local agent block now wins. Then return to the original sdpd-tune task.

## Open questions
- Should the global opencode config be removed now, or kept as a fallback for models not used by the harness?
- Should HARNESS_OPENCODE_* env vars be documented in a startup wrapper or just in AGENTS.md?

## Needs human
- none

## Runs of note
- none
