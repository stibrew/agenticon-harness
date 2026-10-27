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

## 2026-10-27T20:38Z [session] local-20261027T203807Z ended
Implemented self-contained opencode adapter in policy.py; tests pass and global config override verified.
