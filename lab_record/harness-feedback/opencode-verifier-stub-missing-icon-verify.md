---
target: policy
kind: fix
version: 0.1.0
instance: sdpd-tune
evidence: session 2026-10-28 harness hardening; verifier task ses_e7dfa5ab5ffeJRtiQR3dnn5V2M
added: 2026-10-28
---
# opencode verifier stub cannot run the commands its procedure needs

The opencode read-only subagent stubs (`.opencode/agents/verifier.md`,
generated from `policy.READONLY_ALLOWED_COMMANDS`) allow only `rg/grep/find/
ls/cat/head/tail/wc/tree/file/stat` and `git status|log|diff|show|branch`.
But `agents/verifier.md` procedure step 2 requires `tools/bin/icon status` and
`tools/bin/icon verify <RUN> --json`, and step 3 reads `summary.json` (cat is
fine). Under opencode the verifier therefore cannot follow its own procedure;
it returns INCONCLUSIVE even when the evidence is available. Under Claude Code
the subagent inherits the main Bash allowlist, which includes `tools/bin/*`,
so the gap is opencode-only.

Earlier note in this instance claimed the stub "grants python3 via
READONLY_ALLOWED_COMMANDS" and the runtime denied it; that was wrong.
READONLY_ALLOWED_COMMANDS never contained python3, and the verifier is
read-only by design.

Fix options (a permission-scope decision):
- Add the read-only harness commands the verifier needs to
  READONLY_ALLOWED_COMMANDS: `tools/bin/icon status*` and
  `tools/bin/icon verify *` (and `./tools/bin/...` forms). These read state and
  never take the machine lock. Keep `tools/bin/icon build|run|experiment` out.
- Or leave the stubs as they are and require the main agent to run
  `icon verify` and paste the output into the verifier prompt; state that in
  agents/verifier.md and the generated stub so the procedure matches the
  permissions.
