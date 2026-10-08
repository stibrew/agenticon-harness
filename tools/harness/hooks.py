"""Hook handlers for Claude Code and OpenHands. One entry point.

Both runtimes pipe a JSON event to the hook on stdin and read exit code 2
as "block". Claude Code names the event in `hook_event_name`, takes context
as plain stdout and the block reason on stderr; OpenHands names it in
`event_type` (snake_case), takes `{"additionalContext": ...}` or
`{"decision": "deny", "reason": ...}` as JSON on stdout.
"""
import json
import os
import sys
from pathlib import Path

from harness import HarnessError, gitutil, guard, labrecord, session, stats
from harness import util
from harness.config import ROOT, Solve, state_dir

STOP_BLOCK_LIMIT = 3
PROMPT_REMINDER = (
    '[harness] Before acting: check skills/ for a relevant skill (git, '
    'code-style, lab-record, icon-workflow, writing-style, '
    'root-cause-investigator, dialectic, backlog, learn, dead-end) and '
    'activate every relevant one with the Skill tool, then proceed. sudo and '
    'git push are human-only (hard rule 1); builds and runs go through '
    'tools/bin (hard rule 2).')
EVENTS = {'pretooluse': 'PreToolUse', 'posttooluse': 'PostToolUse',
          'userpromptsubmit': 'UserPromptSubmit', 'stop': 'Stop',
          'sessionstart': 'SessionStart', 'sessionend': 'SessionEnd'}
CONTEXT_EVENTS = ('SessionStart', 'UserPromptSubmit')


def detect(payload, environ=None):
    """(protocol, canonical event name) from either runtime's payload."""
    environ = os.environ if environ is None else environ
    if (environ.get('HARNESS_HOOK_PROTOCOL') == 'openhands'
            or 'event_type' in payload or 'OPENHANDS_EVENT_TYPE' in environ):
        protocol = 'openhands'
    else:
        protocol = 'claude-code'
    raw = (payload.get('hook_event_name') or payload.get('event_type')
           or environ.get('OPENHANDS_EVENT_TYPE', ''))
    key = ''.join(ch for ch in str(raw).lower() if ch.isalnum())
    return protocol, EVENTS.get(key, str(raw))


def handle(payload, root=ROOT, protocol='claude-code'):
    """Returns (exit_code, stdout_text, stderr_text), runtime-neutral."""
    event = payload.get('hook_event_name', '')
    handler = {'SessionStart': session_start, 'UserPromptSubmit': prompt,
               'PreToolUse': pre_tool_use, 'Stop': stop,
               'SessionEnd': session_end}.get(event)
    if handler is None:
        return 0, '', ''
    try:
        return handler(payload, Path(root), protocol)
    except Exception as e:  # a broken hook must never take the agent down
        _log_error(root, event, e)
        return 0, '', ''


def _log_error(root, event, error):
    try:
        with open(state_dir(root) / 'hook-errors.log', 'a') as f:
            f.write(f'{util.utc_now()} {event}: {error!r}\n')
    except OSError:
        pass


def session_start(payload, root, protocol):
    text = session.start(root, payload.get('session_id', ''),
                         payload.get('transcript_path', ''))
    return 0, text, ''


def prompt(payload, root, protocol):
    if guard.is_shutdown(root):
        return 2, '', guard.shutdown_message()
    return 0, PROMPT_REMINDER, ''


def pre_tool_use(payload, root, protocol):
    command = (payload.get('tool_input') or {}).get('command')
    if not isinstance(command, str):
        return 0, '', ''
    reason = guard.check_command(command)
    if reason:
        return 2, '', reason
    return 0, '', ''


def stop(payload, root, protocol):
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
               or session.runs_since(solve, started))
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
    message = ('[harness] The session cannot end yet:\n- '
               + '\n- '.join(problems)
               + '\nDo, in order: 1) append a [session] entry to '
               'lab_record/log.md with evidence; 2) rewrite '
               'lab_record/STATE.md; 3) tools/bin/harness session end '
               '--outcome "<one line>"; 4) tools/bin/harness commit -m '
               '"<subject>" lab_record session_stats.csv. Then stop.')
    return 2, '', message


def session_end(payload, root, protocol):
    current = session.current(root)
    if not current.get('id'):
        return 0, '', ''
    session_id = payload.get('session_id') or current.get('id', '')
    usage = stats.transcript_usage(payload.get('transcript_path')
                                   or current.get('transcript', ''))
    if protocol == 'openhands':
        runtime = 'openhands'
    else:
        runtime = stats.runtime_label(usage['model'])
    row = session.finish_row(
        root, session_id, current.get('started', ''), runtime,
        usage['tokens_in'], usage['tokens_out'],
        max(0, usage['human_messages'] - 1))
    _commit_stats(root)
    return 0, json.dumps(row), ''


def _commit_stats(root):
    try:
        name, email = Solve.load(root).git_identity
        if name and email and gitutil.is_dirty(root):
            gitutil.commit(root, 'Record session stats', [],
                           ['session_stats.csv'], name, email)
    except HarnessError:
        pass


def run(payload, root=ROOT, environ=None):
    """(exit_code, stdout, stderr) in the dialect of the calling runtime."""
    environ = os.environ if environ is None else environ
    protocol, event = detect(payload, environ)
    payload = {**payload, 'hook_event_name': event}
    if protocol == 'openhands' and not payload.get('session_id'):
        payload['session_id'] = environ.get('OPENHANDS_SESSION_ID', '')
    code, out, err = handle(payload, root, protocol)
    if protocol != 'openhands':
        return code, out, err
    if code == 2:
        return code, json.dumps({'decision': 'deny', 'reason': err}), ''
    if out and event in CONTEXT_EVENTS:
        return code, json.dumps({'additionalContext': out}), ''
    return code, '', err


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, OSError):
        payload = {}
    root = os.environ.get('HARNESS_ROOT') or ROOT
    code, out, err = run(payload, root)
    if out:
        sys.stdout.write(out + '\n')
    if err:
        sys.stderr.write(err + '\n')
    sys.exit(code)
