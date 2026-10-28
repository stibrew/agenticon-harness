---
worth: later
where: tools/harness/hooks.py:101
added: 2026-10-28
---
# Stop-gate escape depends on a runtime flag the harness does not guarantee

The only way out of the Stop-gate's exit-2 block is
`if payload.get('stop_hook_active') and blocks > STOP_BLOCK_LIMIT`. A runtime
that never sets `stop_hook_active` (opencode has no Claude Code hooks; an API
client may omit it) is blocked from stopping with no bound. `tests/test_hooks.py`
always passes `stop_hook_active: True`, so the unbounded case is untested.

What would settle it: confirm whether every supported runtime sets
`stop_hook_active` on a repeated Stop. If not, make the escape unconditional
after STOP_BLOCK_LIMIT blocks and log the skipped ritual, so a broken harness
cannot trap a session. Security is unaffected: the gate only enforces the lab
record, not sudo or push.
