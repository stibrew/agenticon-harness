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
