"""Hard rule 1: sudo and git push are human-only; three strikes shut down.

Also the command policy used by the Claude Code PreToolUse hook: builds and
runs go through the harness CLIs, never through mpirun or build-icon.sh
directly.
"""
import re

from harness import labrecord, util
from harness.config import state_dir

STRIKE_LIMIT = 3

# A command word counts only at the start of a command segment, so that
# `grep sudo file` or `echo "do not git push"` are not flagged.
_START = r'(?:^|[;&|(`"\']\s*|\b(?:exec|nohup|time|command)\s+)'
_ENV_PREFIX = r'(?:env\s+(?:\w+=\S*\s+)*)?'
_GIT_OPTS = r'(?:\s+(?:-C\s+\S+|-c\s+\S+|--?[\w-]+(?:=\S+)?))*'

PRIVILEGE = re.compile(_START + _ENV_PREFIX + r'(?:sudo|doas|pkexec)\b')
SU = re.compile(_START + r'su(?:\s+-|\s+root|\s*$|\s+-c)')
PUSH = re.compile(_START + _ENV_PREFIX + r'git' + _GIT_OPTS + r'\s+push\b')
RAW_RUN = re.compile(
    _START + _ENV_PREFIX + r'(?:mpirun|mpiexec|orterun)\b'
    r'|' + _START + r'(?:bash\s+|sh\s+)?\S*\.run_start\b'
    r'|' + _START + r'(?:bash\s+|sh\s+)?\S*build-icon\.sh\b')

DENIED_PRIVILEGE = ('[harness] Denied: sudo/doas/pkexec/su are human-only '
                    '(hard rule 1). Record the exact command under "Needs '
                    'human" in lab_record/STATE.md and continue with work '
                    'that does not depend on it.')
DENIED_PUSH = ('[harness] Denied: git push is human-only (hard rule 1). The '
               'user pushes from the host. Commit with tools/bin/harness-'
               'commit and continue.')
DENIED_RUN = ('[harness] Denied: builds and runs go through tools/bin/icon-'
              'build, tools/bin/icon experiment and tools/bin/icon run (hard '
              'rule 2), which take the machine lock and register the result.')


def check_command(command):
    """Reason to deny a shell command, or None."""
    for segment in command.splitlines():
        if PRIVILEGE.search(segment) or SU.search(segment):
            return DENIED_PRIVILEGE
        if PUSH.search(segment):
            return DENIED_PUSH
        if RAW_RUN.search(segment):
            return DENIED_RUN
    return None


def _strikes_path(root):
    return state_dir(root) / 'strikes.json'


def shutdown_path(root):
    return state_dir(root) / 'shutdown'


def is_shutdown(root):
    return shutdown_path(root).exists()


def current_session_id(root):
    session = util.read_json(state_dir(root) / 'session.json', {})
    return session.get('id', '')


def strike_count(root, session_id=None):
    session_id = session_id or current_session_id(root) or 'no-session'
    data = util.read_json(_strikes_path(root), {})
    return len(data.get(session_id, []))


def strike(root, what, reason, session_id=None, command=''):
    """Records a refused sudo/push request; returns (count, shut_down, text)."""
    session_id = session_id or current_session_id(root) or 'no-session'
    data = util.read_json(_strikes_path(root), {})
    entries = data.setdefault(session_id, [])
    entries.append({'what': what, 'reason': reason, 'at': util.utc_now()})
    util.write_json(_strikes_path(root), data)
    count = len(entries)
    if command:
        labrecord.add_needs_human(root, command, f'{what} request, refused')
    if count >= STRIKE_LIMIT:
        util.write_json(shutdown_path(root), {
            'at': util.utc_now(), 'session': session_id, 'what': what,
            'reason': reason})
        labrecord.append_log(root, 'refused',
                             f'{what} request {count}/{STRIKE_LIMIT}: '
                             'harness shut down', reason)
        return count, True, shutdown_message(what)
    labrecord.append_log(root, 'refused',
                         f'{what} request {count}/{STRIKE_LIMIT}', reason)
    remaining = STRIKE_LIMIT - count
    return count, False, (
        f'[harness] Refused: {what} is human-only (hard rule 1). Strike '
        f'{count} of {STRIKE_LIMIT} this session; {remaining} more and the '
        'harness shuts down. The user runs such commands themselves; the '
        'exact command belongs under "Needs human" in lab_record/STATE.md.')


def shutdown_message(what='sudo/push'):
    return (f'[harness] SHUTDOWN: {STRIKE_LIMIT} requests to run {what} in '
            'this session. sudo and git push are human-only; the harness '
            'refuses further prompts until a human runs '
            'tools/bin/harness guard reset. The state is in '
            'lab_record/STATE.md.')


def reset(root):
    shutdown_path(root).unlink(missing_ok=True)
    _strikes_path(root).unlink(missing_ok=True)
