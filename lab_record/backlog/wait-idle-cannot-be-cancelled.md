---
worth: later
where: tools/harness/machine.py:118
added: 2026-10-28
---
# wait_idle cannot be cancelled

`machine.wait_idle` loops on `sleep(interval-s)` for up to `timeout-s` and
checks nothing else: not the shutdown flag, not whether the lock is still held
by this job, not a stop file. A gated run can only be cancelled by killing the
runner. Combined with the lock being held across the gate (plan Task 9 fixes
the heartbeat part), a 30-minute wait blocks the machine with no clean cancel.

Worth doing only if a long gate wait is seen in practice; `icon status` should
at least say why the job is waiting. Cosmetic until it bites.
