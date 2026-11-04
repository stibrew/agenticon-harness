"""Session markers, start context and end-of-session bookkeeping.

Claude Code drives this through hooks; other runtimes call
`harness session start` and `harness session end` themselves.
"""
import os
import shutil
import time
from pathlib import Path

from harness import HarnessError, gitutil, guard, labrecord, registry
from harness import stats, util
from harness.config import Solve, state_dir

STATE_LINES = 80
# A fresh agent needs the recent history, not just the last three entries: the
# decision that already ruled an approach out is often further back, and not
# seeing it is what makes a long task re-litigate and re-run (drift fix D6).
LOG_ENTRIES = 8
DECISION_ENTRIES = 12
RUNS_SHOWN = 3
# A session that has not been heard from for this long is treated as dead
# when the next session starts. Generous: an agent can spend a while in one
# long tool call without a prompt or tool-use hook.
SESSION_STALE_AFTER_S = 1800.0


def session_file(root):
    return state_dir(root) / 'session.json'


def current(root):
    return util.read_json(session_file(root), {})


def checkpoint_committed(root):
    """The session's checkpoint commit hash, or '' if none yet.

    The commit unit is the session (one checkpoint commit per session); the
    hash is recorded so a second commit in the same session can be refused.
    """
    return current(root).get('checkpoint_commit', '')


def mark_checkpoint(root, commit):
    """Records the session's checkpoint commit."""
    data = current(root)
    if not data.get('id'):
        return
    data['checkpoint_commit'] = commit
    util.write_json(session_file(root), data)


def heartbeat(root):
    """Marks the current session as alive; called from the prompt/tool hooks."""
    data = current(root)
    if not data.get('id'):
        return
    now = time.time()
    data['heartbeat'] = util.utc_now()
    data['heartbeat_ts'] = now
    util.write_json(session_file(root), data)


def session_age_s(root, data=None):
    """Seconds since the last session heartbeat, or None if never seen."""
    data = data if data is not None else current(root)
    ts = data.get('heartbeat_ts') or data.get('started_ts')
    if not ts:
        return None
    return max(0.0, time.time() - ts)


def start(root, session_id='', transcript=''):
    """Marks a session start and returns the context text for the agent."""
    session_id = session_id or f'local-{util.stamp()}'
    now = time.time()
    data = {'id': session_id, 'started': util.utc_now(),
            'started_ts': now, 'heartbeat': util.utc_now(),
            'heartbeat_ts': now, 'transcript': transcript,
            'stop_blocks': 0}
    util.write_json(session_file(root), data)
    outcome = outcome_file(root, session_id)
    outcome.unlink(missing_ok=True)
    return context(root, data)


def outcome_file(root, session_id):
    return state_dir(root) / 'sessions' / f'{session_id}.json'


def context(root, session=None):
    """What a fresh agent needs first: task, state, log tail, git, jobs."""
    root = Path(root)
    session = session or current(root)
    try:
        harness_version = (root / 'VERSION').read_text().strip()
    except FileNotFoundError:
        harness_version = '?'
    lines = [f"[agenticon] session {session.get('id', '?')} started "
             f"{session.get('started', '?')}; harness {harness_version}"]
    try:
        solve = Solve.load(root)
        goal = solve.goal or '(goal not set in solve.json)'
        lines.append(f'[agenticon] task "{solve.name}": {goal}')
        lines.append(f'[agenticon] icon.source-dir: '
                     f'{solve.icon_source_dir or "(not set)"}; build-dir: '
                     f'{solve.icon_env_dir or "(not set)"}')
    except HarnessError as e:
        solve = None
        lines.append(f'[agenticon] {e}')
    if solve is not None:
        from harness import issues, pr  # local: network only when configured
        lines.extend(issues.task_lines(root))
        record = pr.load(root)
        if record:
            lines.append(
                f"[agenticon] PR for {record['repo']} issue(s) "
                f"{record['issues']}: {record['status']}"
                + (f" {record['url']}" if record.get('url') else
                   f" (branch {record['branch']}, not opened yet)")
                + '; `tools/bin/harness pr status` re-checks; the task is '
                'done when it is merged and closed the issue')
    strikes = guard.strike_count(root, session.get('id'))
    if guard.is_shutdown(root):
        lines.append('[agenticon] SHUTDOWN flag is set: a human must run '
                     'tools/bin/harness guard reset before work continues.')
    elif strikes:
        lines.append(f'[agenticon] sudo/push strikes this session: {strikes} '
                     f'of {guard.STRIKE_LIMIT}')
    lines.append('--- lab_record/STATE.md ---')
    lines.append(_head(root / labrecord.STATE, STATE_LINES))
    lines.append(f'--- last {LOG_ENTRIES} log entries ---')
    lines.append(labrecord.last_entries(root, LOG_ENTRIES) or '(none)')
    prior = labrecord.entries_with_tags(root, labrecord.DECISION_TAGS,
                                        DECISION_ENTRIES)
    if prior:
        lines.append(f'--- earlier decisions, deviations, dead-ends and '
                     f'needs-human (last {DECISION_ENTRIES}) ---')
        lines.append(prior)
    if solve is not None:
        from harness import dod  # lazy: avoids a config import cycle
        lines.append(f'[agenticon] {dod.summary(root)}')
        from verification import ledger  # lazy, as above
        lines.append(f'[agenticon] {ledger.summary(solve)}')
    lines.append('--- git status (harness) ---')
    lines.append(gitutil.git(root, 'status', '--short', check=False).strip()
                 or '(clean)')
    if solve is not None:
        from harness import icon  # avoids an import cycle at module load
        lines.append('--- icon status ---')
        try:
            lines.append(icon.status_text(solve, runs=RUNS_SHOWN))
        except HarnessError as e:
            lines.append(str(e))
    lines.append('[agenticon] end the session with: log.md [session] entry, '
                 'rewrite STATE.md, tools/bin/harness session end --outcome '
                 '"...", tools/bin/harness commit -m "..." lab_record '
                 'session_stats.csv (AGENTS.md, Session protocol).')
    return '\n'.join(lines)


def _head(path, n):
    try:
        lines = Path(path).read_text().splitlines()
    except FileNotFoundError:
        return '(missing)'
    text = '\n'.join(lines[:n])
    if len(lines) > n:
        text += f'\n... ({len(lines) - n} more lines)'
    return text


def end(root, outcome, comment='', skills_gained='', task_complete=False,
        runtime='', tokens_in='', tokens_out=''):
    """Records the agent's own account of the session.

    Under Claude Code the SessionEnd hook turns this into the stats row;
    elsewhere the row is appended here.
    """
    root = Path(root)
    session = current(root)
    session_id = session.get('id') or f'local-{util.stamp()}'
    if task_complete:
        # Refuse to declare the task done until every definition-of-done item
        # is ticked in lab_record/dod.md (drift fix D4).
        from harness import dod, pr  # lazy: avoids a config import cycle
        dod.check_complete(root)
        # With solve.json github.issues the work is done only through a
        # merged PR that closed the issue(s).
        pr.check_merged(root)
    data = {'outcome': outcome, 'comment': comment,
            'skills_gained': skills_gained, 'task_complete': task_complete,
            'ended': util.utc_now()}
    util.write_json(outcome_file(root, session_id), data)
    labrecord.append_log(root, 'session', f'{session_id} ended', outcome)
    if task_complete:
        clean_tmp(root)
    if os.environ.get('HARNESS_RUNTIME') == 'claude-code':
        return session_id, None
    row = finish_row(root, session_id, session.get('started', ''),
                     runtime or os.environ.get('HARNESS_RUNTIME') or 'other',
                     tokens_in, tokens_out, human_interventions='')
    return session_id, row


def finish_row(root, session_id, started, runtime, tokens_in, tokens_out,
               human_interventions):
    """Builds and appends the session_stats.csv row; once per session id."""
    root = Path(root)
    existing = registry.find_row(root / stats.STATS, 'session_id', session_id)
    if existing:
        return existing
    outcome = util.read_json(outcome_file(root, session_id), {})
    previous = stats.previous_checkpoint(root)
    checkpoint = gitutil.head(root)
    row = {'session_id': session_id, 'started': started,
           'ended': util.utc_now(), 'runtime': runtime,
           'tokens-in': tokens_in, 'tokens-out': tokens_out,
           'checkpoint-path': checkpoint,
           'diff-to-previous-state': stats.state_diff(root, previous),
           'comments': outcome.get('comment', ''),
           'new-outcome': outcome.get('outcome', ''),
           'path-to-skills-gained': outcome.get('skills_gained', ''),
           'human-interventions': human_interventions}
    stats.append_row(root, row)
    return row


def clean_tmp(root):
    try:
        solve = Solve.load(root)
    except HarnessError:
        return
    if solve.tmp_persist or not solve.tmp_dir.is_dir():
        return
    for child in solve.tmp_dir.iterdir():
        if child.name == '.gitkeep':
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


def runs_since(solve, started):
    """Run and build ids registered after the ISO timestamp `started`."""
    return (registry.ids_since(solve.registry, 'run_id', started)
            + registry.ids_since(solve.builds_registry, 'build_id', started))


def reconcile(root, stale_after_s=SESSION_STALE_AFTER_S):
    """Closes out a session that stalled or died without the end ritual.

    Meant to be cheap and non-blocking: it reads session.json, the lock and
    the job registry only, never waits on a running job or holds the lock. It
    is idempotent: once the interrupted session is marked, a second call is a
    no-op. Returns a dict describing what it did.
    """
    root = Path(root)
    data = current(root)
    session_id = data.get('id', '')
    result = {'session': session_id, 'interrupted': False, 'stale_lock': '',
              'running_jobs': []}
    if not session_id:
        return result
    if outcome_file(root, session_id).is_file():
        return result  # already ended cleanly
    age = session_age_s(root, data)
    if age is None or age <= stale_after_s:
        return result  # live, or too young to judge
    from harness import icon  # lazy: avoids an import cycle at module load
    try:
        solve = Solve.load(root)
    except HarnessError:
        solve = None
    if solve is not None:
        lk = icon.lock(solve)
        had_lock = lk.path.exists()
        if lk.status() is None and had_lock:
            # status() dropped a stale holder: the file is gone now.
            result['stale_lock'] = 'cleared'
        for job_dir, status in icon.jobs(solve):
            if status.get('state') in ('running', 'stale'):
                result['running_jobs'].append(job_dir.name)
    # Mark the dead session as interrupted and give it an outcome file so the
    # stop-gate and session.end do not fight over it.
    util.write_json(outcome_file(root, session_id), {
        'outcome': 'interrupted: no heartbeat for '
                   f'{age:.0f}s, closed by reconcile',
        'comment': '', 'skills_gained': '', 'task_complete': False,
        'ended': util.utc_now(), 'reconciled': True})
    body = (f'session {session_id} had no heartbeat for {age:.0f}s and no '
            'outcome; marked interrupted by reconcile')
    if result['running_jobs']:
        body += '; still running: ' + ', '.join(result['running_jobs'])
    labrecord.append_log(root, 'session', f'{session_id} interrupted', body)
    result['interrupted'] = True
    return result
