"""Claude Code hook handlers. One entry point.

Claude Code pipes a JSON event to the hook on stdin, names the event in
`hook_event_name`, takes context as plain stdout and reads exit code 2 as
"block", with the reason on stderr.
"""
import json
import os
import sys
from pathlib import Path

from harness import HarnessError, config, gitutil, guard, labrecord, session
from harness import skillroute, stats, util
from harness.config import ROOT, Solve, state_dir

STOP_BLOCK_LIMIT = 3
def handle(payload, root=ROOT):
    """Returns (exit_code, stdout_text, stderr_text)."""
    event = payload.get('hook_event_name', '')
    handler = {'SessionStart': session_start, 'UserPromptSubmit': prompt,
               'PreToolUse': pre_tool_use, 'Stop': stop,
               'SessionEnd': session_end}.get(event)
    if handler is None:
        return 0, '', ''
    try:
        return handler(payload, Path(root))
    except Exception as e:  # a broken hook must never take the agent down
        _log_error(root, event, e)
        return 0, '', ''


def _log_error(root, event, error):
    try:
        with open(state_dir(root) / 'hook-errors.log', 'a') as f:
            f.write(f'{util.utc_now()} {event}: {error!r}\n')
    except OSError:
        pass


def session_start(payload, root):
    # Close out a previous session that stalled without the end ritual, so a
    # stale lock and an unrecorded session are not inherited silently.
    session.reconcile(root)
    text = session.start(root, payload.get('session_id', ''),
                         payload.get('transcript_path', ''))
    return 0, text, ''


def prompt(payload, root):
    if guard.is_shutdown(root):
        return 2, '', guard.shutdown_message()
    session.heartbeat(root)
    return 0, skillroute.prompt_reminder(root, payload.get('prompt', '')), ''


def pre_tool_use(payload, root):
    session.heartbeat(root)
    tool = payload.get('tool_name')
    tool_input = payload.get('tool_input') or {}
    if tool in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit'):
        path = (tool_input.get('file_path') or tool_input.get('path')
                or tool_input.get('notebook_path'))
        reason = guard.check_write(root, path, _write_scope(root))
        if reason:
            return 2, '', reason
        needed = skillroute.for_write(root, path, _new_text(tool_input))
        return _skill_gate(payload, root, needed, f'Writing {path}')
    command = tool_input.get('command')
    if not isinstance(command, str):
        return 0, '', ''
    reason = guard.check_command(command)
    if reason:
        return 2, '', reason
    reason = guard.check_command_write(root, command, _write_scope(root))
    if reason:
        return 2, '', reason
    needed = skillroute.for_command(root, command)
    return _skill_gate(payload, root, needed, 'This command')


def _new_text(tool_input):
    edits = tool_input.get('edits') or []
    return '\n'.join([tool_input.get('content') or '',
                      tool_input.get('new_string') or '',
                      tool_input.get('new_source') or '']
                     + [e.get('new_string') or '' for e in edits
                        if isinstance(e, dict)])


def _skill_gate(payload, root, needed, what):
    """Deny (or remind) when work needs a skill the session has not
    activated. Unknown transcript: no gate, since nothing can be checked."""
    if not needed:
        return 0, '', ''
    try:
        solve = Solve.load(root)
    except HarnessError:
        solve = None
    mode = skillroute.gate_mode(solve)
    if mode == 'off':
        return 0, '', ''
    have = skillroute.loaded(root, payload.get('session_id', ''),
                             payload.get('transcript_path', ''))
    if have is None:
        return 0, '', ''
    missing = [s for s in needed if s not in have]
    if not missing:
        return 0, '', ''
    message = skillroute.missing_message(missing, what)
    if mode == 'remind':
        return 0, json.dumps({'hookSpecificOutput': {
            'hookEventName': 'PreToolUse',
            'additionalContext': message}}), ''
    return 2, '', message


def _write_scope(root):
    try:
        return Solve.load(root).allowed_scope_write
    except HarnessError:
        return []


def stop(payload, root):
    if guard.is_shutdown(root):
        return 0, '', ''
    current = session.current(root)
    if not current.get('id'):  # a session the harness never saw start
        return 0, '', ''
    started = current.get('started', '')
    started_ts = current.get('started_ts', 0)
    try:
        solve = Solve.load(root)
    except HarnessError:
        return 0, '', ''
    changed = (gitutil.is_dirty(root, exclude=('session_stats.csv',
                                                '.harness/'))
               or session.runs_since(solve, started)
               or labrecord.latest_mtime(root / config.LAB_RECORD_DIR)
               > started_ts
               or labrecord.latest_mtime(root / config.OUTPUT_DIR)
               > started_ts)
    if not changed:
        return 0, '', ''
    problems = []
    if labrecord.state_mtime(root) < started_ts:
        problems.append('lab_record/STATE.md was not rewritten this session')
    if not session.outcome_file(root, current.get('id', '')).is_file():
        problems.append('tools/bin/harness session end was not run')
    if not problems:
        return 0, '', ''
    blocks = current.get('stop_blocks', 0) + 1
    current['stop_blocks'] = blocks
    util.write_json(session.session_file(root), current)
    if payload.get('stop_hook_active') and blocks > STOP_BLOCK_LIMIT:
        labrecord.append_log(root, 'session', 'ended without the end ritual',
                             '; '.join(problems))
        return 0, '', ''
    message = ('[agenticon] The session cannot end yet:\n- '
               + '\n- '.join(problems)
               + '\nDo, in order: 1) append a [session] entry to '
               'lab_record/log.md with evidence; 2) rewrite '
               'lab_record/STATE.md; 3) tools/bin/harness session end '
               '--outcome "<one line>"; 4) tools/bin/harness commit -m '
               '"<subject>" lab_record session_stats.csv. Then stop.')
    return 2, '', message


def session_end(payload, root):
    current = session.current(root)
    if not current.get('id'):
        return 0, '', ''
    session_id = payload.get('session_id') or current.get('id', '')
    usage = stats.transcript_usage(payload.get('transcript_path')
                                   or current.get('transcript', ''))
    row = session.finish_row(
        root, session_id, current.get('started', ''),
        stats.runtime_label(usage['model']),
        usage['tokens_in'], usage['tokens_out'],
        max(0, usage['human_messages'] - 1))
    _commit_stats(root)
    return 0, json.dumps(row), ''


def _commit_stats(root):
    """Commits session_stats.csv when the repo tracks it.

    In a template checkout the file is gitignored (instance state), so there
    is nothing to commit and this is a no-op. It is committed only when the
    instance deliberately tracks it.
    """
    try:
        solve = Solve.load(root)
        name, email = solve.git_identity
        if not name or not email:
            return
        path = root / stats.STATS
        if not path.is_file():
            return
        ignored = gitutil.git(root, 'check-ignore', stats.STATS, check=False)
        if ignored.strip():
            return
        gitutil.commit(root, 'Record session stats', [],
                       [stats.STATS], name, email)
    except HarnessError:
        pass


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        payload = {}
    root = os.environ.get('HARNESS_ROOT') or ROOT
    code, out, err = handle(payload, root)
    if out:
        sys.stdout.write(out + '\n')
    if err:
        sys.stderr.write(err + '\n')
    sys.exit(code)
