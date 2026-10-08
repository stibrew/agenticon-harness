"""Session markers, start context and end-of-session bookkeeping.

Claude Code drives this through hooks; other runtimes call
`harness-session start` and `harness-session end` themselves.
"""
import os
import shutil
import time
from pathlib import Path

from harness import HarnessError, gitutil, guard, labrecord, registry
from harness import stats, util
from harness.config import Solve, state_dir

STATE_LINES = 80
LOG_ENTRIES = 3
RUNS_SHOWN = 3


def session_file(root):
    return state_dir(root) / 'session.json'


def current(root):
    return util.read_json(session_file(root), {})


def start(root, session_id='', transcript=''):
    """Marks a session start and returns the context text for the agent."""
    session_id = session_id or f'local-{util.stamp()}'
    data = {'id': session_id, 'started': util.utc_now(),
            'started_ts': time.time(), 'transcript': transcript,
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
    lines = [f"[harness] session {session.get('id', '?')} started "
             f"{session.get('started', '?')}; harness {harness_version}"]
    try:
        solve = Solve.load(root)
        goal = solve.goal or '(goal not set in solve.json)'
        lines.append(f'[harness] task "{solve.name}": {goal}')
        lines.append(f'[harness] icon.source-dir: '
                     f'{solve.icon_source_dir or "(not set)"}; build-dir: '
                     f'{solve.icon_env_dir or "(not set)"}')
    except HarnessError as e:
        solve = None
        lines.append(f'[harness] {e}')
    strikes = guard.strike_count(root, session.get('id'))
    if guard.is_shutdown(root):
        lines.append('[harness] SHUTDOWN flag is set: a human must run '
                     'tools/bin/harness-guard reset before work continues.')
    elif strikes:
        lines.append(f'[harness] sudo/push strikes this session: {strikes} '
                     f'of {guard.STRIKE_LIMIT}')
    lines.append('--- lab_record/STATE.md ---')
    lines.append(_head(root / labrecord.STATE, STATE_LINES))
    lines.append(f'--- last {LOG_ENTRIES} log entries ---')
    lines.append(labrecord.last_entries(root, LOG_ENTRIES) or '(none)')
    lines.append('--- git status (harness) ---')
    lines.append(gitutil.git(root, 'status', '--short', check=False).strip()
                 or '(clean)')
    if solve is not None:
        from harness import icon  # avoids an import cycle at module load
        lines.append('--- icon-status ---')
        try:
            lines.append(icon.status_text(solve, runs=RUNS_SHOWN))
        except HarnessError as e:
            lines.append(str(e))
    lines.append('[harness] end the session with: log.md [session] entry, '
                 'rewrite STATE.md, tools/bin/harness-session end --outcome '
                 '"...", tools/bin/harness-commit -m "..." lab_record '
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
    for existing in registry.rows(root / stats.STATS):
        if existing.get('session_id') == session_id:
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
    found = []
    for path, key in ((solve.registry, 'run_id'),
                      (solve.builds_registry, 'build_id')):
        for row in registry.rows(path):
            if row.get('recorded_utc', '') > started:
                found.append(row.get(key, '?'))
    return found
