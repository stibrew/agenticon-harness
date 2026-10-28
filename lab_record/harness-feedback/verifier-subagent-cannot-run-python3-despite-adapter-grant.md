---
target: policy
kind: fix
version: 0.1.0
instance: sdpd-tune
evidence: session 2026-10-28 harness hardening; verifier task ses_e7dfa5ab5ffeJRtiQR3dnn5V2M
added: 2026-10-28
---
# Verifier subagent cannot run python3 despite adapter grant

The generated .opencode/agents/verifier.md grants a read-only subagent python3 via READONLY_ALLOWED_COMMANDS, but the runtime denied python3 to a verifier subagent this session; it returned INCONCLUSIVE because it could not run the tests. Either the verifier stub should not advertise python3, or the permission wiring should honour it.
