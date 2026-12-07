"""Session markers, start context and end-of-session bookkeeping.

Claude Code drives this through hooks; other runtimes call
`harness session start` and `harness session end` themselves.
"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from harness import HarnessError, gitutil, guard, labrecord, registry, util
from harness.config import Solve, state_dir

STATS = 'session_stats.csv'
# registry.header skips '#' lines; the comment marks the optional columns.
HEADER = ('# optional from the 5th column\n'
          'session_id,started,ended,runtime,tokens-in,tokens-out,'
          'checkpoint-path,diff-to-previous-state,comments,'
          'new-outcome,path-to-skills-gained,human-interventions\n')
# Token counts sit in the last assistant messages; the SessionEnd hook has a
# fixed timeout, so only the transcript's tail is read.
TRANSCRIPT_TAIL_BYTES = 32 * 1024 * 1024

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


def start(root, session_id='', transcript='', source=''):
    """Marks a session start and returns the context text for the agent."""
    session_id = session_id or f'local-{util.stamp()}'
    now = time.time()
    data = {'id': session_id, 'started': util.utc_now(),
            'started_ts': now, 'heartbeat': util.utc_now(),
            'heartbeat_ts': now, 'transcript': transcript}
    util.write_json(session_file(root), data)
    from harness import unattended
    unattended.session_started(root, session_id, source)
    outcome = outcome_file(root, session_id)
    outcome.unlink(missing_ok=True)
    _ensure_dod(root)
    _link_extensions(root)
    return context(root, data)


def _link_extensions(root):
    """Links the skills of the extensions solve.json enables into skills/
    (harness.extensions); context() reports a bad extensions list."""
    from harness import extensions  # lazy: avoids a config import cycle
    try:
        extensions.link_skills(root)
    except (HarnessError, OSError):
        pass


def _ensure_dod(root):
    """Creates lab_record/dod.md at the first session of a task, so the
    human does not run `harness dod init` between editing solve.json and
    starting the agent. An existing checklist is left alone."""
    from harness import dod  # lazy: avoids a config import cycle
    try:
        if not (Path(root) / dod.DOD).is_file() and dod.item_specs(root):
            dod.write(root)
    except HarnessError:
        pass  # context() reports what is wrong with the definition of done


def outcome_file(root, session_id):
    return state_dir(root) / 'sessions' / f'{session_id}.json'


def context(root, session=None):
    """What a fresh agent needs first: task, state, log tail, git, jobs."""
    root = Path(root)
    session = session or current(root)
    harness_version = util.harness_version(root) or '?'
    lines = [f"[agenticon] session {session.get('id', '?')} started "
             f"{session.get('started', '?')}; harness {harness_version}"]
    try:
        solve = Solve.load(root)
        goal = solve.goal or ('(the GitHub issues below)'
                              if solve.get('github', default=None)
                              else '(goal not set in solve.json)')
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
        from harness import extensions
        try:
            for name in extensions.enabled(root):
                skills = ', '.join(d.name for d in
                                   extensions.skill_dirs(root, name))
                lines.append(f'[agenticon] extension {name}: read '
                             f'extensions/{name}/README.md'
                             + (f'; skills {skills}' if skills else ''))
        except HarnessError as e:
            lines.append(f'[agenticon] {e}')
        record = pr.load(root)
        if record:
            lines.append(
                f"[agenticon] PR for {record['repo']} issue(s) "
                f"{record['issues']}: {record['status']}"
                + (f" {record['url']}" if record.get('url') else
                   f" (branch {record['branch']}, not opened yet)")
                + '; `tools/bin/harness pr status` re-checks; the task is '
                'done when it is merged and closed the issue')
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
        from harness import unattended
        lines.append(f'[agenticon] {unattended.summary(root)}')
        from harness import drift  # lazy, as above
        lines.append(f'[agenticon] {drift.summary(solve)}')
    lines.extend(_denial_lines(root, session.get('id')))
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


def _denial_lines(root, session_id):
    """What the guard denied in the session before this one."""
    earlier = [d for d in guard.denials(root)
               if d.get('session') != session_id]
    if not earlier:
        return []
    last = earlier[-1].get('session', '')
    count = sum(1 for d in earlier if d.get('session', '') == last)
    return [f'[agenticon] the command guard denied {count} call(s) in the '
            f"previous session ({last or 'no id'}); "
            f'{len(earlier)} in all (.harness/guard-denials.jsonl). The '
            f"last: {earlier[-1].get('reason', '')}"]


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
    existing = registry.find_row(root / STATS, 'session_id', session_id)
    if existing:
        return existing
    outcome = util.read_json(outcome_file(root, session_id), {})
    row = {'session_id': session_id, 'started': started,
           'ended': util.utc_now(), 'runtime': runtime,
           'tokens-in': tokens_in, 'tokens-out': tokens_out,
           'checkpoint-path': gitutil.head(root),
           'diff-to-previous-state': '',
           'comments': outcome.get('comment', ''),
           'new-outcome': outcome.get('outcome', ''),
           'path-to-skills-gained': outcome.get('skills_gained', ''),
           'human-interventions': human_interventions}
    registry.append(root / STATS, row)
    return row


def transcript_usage(path):
    """Token totals, human message count and model from the tail of a
    Claude Code transcript (JSONL); zeros when it cannot be read."""
    usage = {'tokens_in': 0, 'tokens_out': 0, 'human_messages': 0,
             'model': ''}
    try:
        with open(path, 'rb') as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            lines = f.read().decode(errors='replace').splitlines()
    except (TypeError, OSError):
        return usage
    if size > TRANSCRIPT_TAIL_BYTES:
        lines = lines[1:]  # cut mid-line
    for line in lines:
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = entry.get('message') or {}
        if entry.get('type') == 'assistant':
            u = message.get('usage') or {}
            usage['tokens_in'] += (u.get('input_tokens', 0)
                                   + u.get('cache_creation_input_tokens', 0)
                                   + u.get('cache_read_input_tokens', 0))
            usage['tokens_out'] += u.get('output_tokens', 0)
            usage['model'] = message.get('model') or usage['model']
        elif entry.get('type') == 'user' and not entry.get('isMeta'):
            content = message.get('content')
            if (isinstance(content, str) and not content.startswith('<')) or (
                    isinstance(content, list) and any(
                        isinstance(b, dict) and b.get('type') == 'text'
                        for b in content)):
                usage['human_messages'] += 1
    return usage


def runtime_label(model=''):
    try:
        version = subprocess.run(['claude', '--version'], capture_output=True,
                                 text=True, timeout=10).stdout.split()[0]
    except (OSError, IndexError, subprocess.TimeoutExpired):
        version = 'unknown'
    label = f'claude-code/{version}'
    return f'{label}+{model}' if model else label


def clean_tmp(root):
    try:
        solve = Solve.load(root)
    except HarnessError:
        return
    tmp = solve.tmp_dir
    # Only scratch inside the harness is emptied: a `tmp` override may point
    # at a directory other things use.
    if not tmp.is_dir() or Path(root).resolve() not in tmp.resolve().parents:
        return
    for child in tmp.iterdir():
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
