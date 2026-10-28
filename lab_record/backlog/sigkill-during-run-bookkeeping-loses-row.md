---
worth: later
where: tools/harness/icon.py:541
added: 2026-10-28
---
# SIGKILL during run bookkeeping can still lose the runs.csv row

`execute_run` releases the lock and restores signal handlers, then calls
`_record_run` (summary.json, status.json, runs.csv). `_record_run` is wrapped
so an exception there marks the job failed, but a SIGKILL in the window after
the job finishes and before the row is appended still leaves no runs.csv entry.
The job directory and run.log survive, so the run is recoverable by hand;
nothing renews it automatically.

What would settle it: a durable intent record written before the job starts
(a pending row appended when the run is prepared, updated to the final status
after). That turns a lost run into a visible "started, never finished" row.
Worth doing only if a lost row is actually seen; the failure needs a kill at a
narrow moment.
