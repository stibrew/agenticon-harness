---
target: policy
kind: addition
version: 0.1.0
instance: sdpd-tune
evidence: session config investigation, test run 49 OK
added: 2026-10-27
---
# Self-contained opencode adapter with model/agent/provider placeholders

The generated .opencode/opencode.json now defines model, default_agent, a complete agent block (build, explore, plan, critic), and a providers block so the global ~/.config/opencode/opencode.jsonc no longer leaks its build/explore/plan/critic agents into harness sessions. Provider endpoints and models are read from HARNESS_OPENCODE_MODEL, HARNESS_OPENCODE_BASE_URL, HARNESS_OPENCODE_API_KEY, and HARNESS_OPENCODE_CRITIC_MODEL so they can change per session via harness sync. The .opencode/agents stubs for verifier and plan-review now include model, temperature, tools, and explicit read-only bash permissions. tests/test_adapters.py has new assertions for the self-contained config and enriched stubs. All 49 tests pass; opencode debug config confirms the build agent prompt is now AGENTS.md and the default model is local.
