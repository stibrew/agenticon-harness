"""The one cap on an agent: how long it may work without a human.

  "allowed-scope": {"max-unattended-hours": 8}

The clock starts when a session starts and restarts at every message the
human sends (the Claude Code SessionStart and UserPromptSubmit hooks write
.harness/last-human.json). Once the agent has worked longer than the cap
since then, the PreToolUse hook denies every tool call except writing
lab_record/*.md, so the agent can save its state and stop. The next message
from the human restarts the clock: answering the agent is how the cap is
extended. Absent, null or 0 means no cap.

opencode has no hooks, so there nothing records the human or enforces the
cap.
"""
import time
from pathlib import Path

from harness import HarnessError, util
from harness.config import Solve, state_dir

KEY = 'max-unattended-hours'
CLOCK = 'last-human.json'
# allowed-scope keys of earlier versions: a file that still has them is told
# at session start that they no longer cap anything.
RETIRED = 'budget'


def cap_hours(solve):
    """The cap in hours, or None for no cap."""
    value = solve.get('allowed-scope', KEY, default=None)
    if value in (None, '', 0):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or value < 0:
        raise HarnessError(f'solve.json allowed-scope.{KEY}: a number of '
                           f'hours, not {value!r}')
    return float(value)


def human_seen(root, now=None):
    """The human is here: a session started or they sent a message."""
    util.write_json(state_dir(root) / CLOCK, {
        'ts': time.time() if now is None else now, 'at': util.utc_now()})


def unattended_s(root, now=None):
    """Seconds since the human was last seen, or None if never."""
    data = util.read_json(state_dir(root) / CLOCK) or {}
    if 'ts' not in data:
        return None
    return max(0.0, (time.time() if now is None else now) - float(data['ts']))


def reached(root, now=None):
    """Text for a denial once the cap is passed, else ''."""
    try:
        cap = cap_hours(Solve.load(root))
    except HarnessError:
        return ''
    seconds = unattended_s(root, now)
    if cap is None or seconds is None or seconds < cap * 3600:
        return ''
    return (f'[agenticon] Denied: the agent has worked {seconds / 3600:.1f} h '
            f'without a message from the human, past solve.json '
            f'allowed-scope.{KEY} ({cap:g} h). Only writes to lab_record/*.md '
            'are allowed: write lab_record/STATE.md (status, next step, '
            'needs human) and stop. The human extends the time by sending a '
            'message.')


def summary(root):
    """One line for the session start."""
    try:
        solve = Solve.load(root)
        cap = cap_hours(solve)
    except HarnessError as e:
        return str(e)
    line = (f'unattended cap: {cap:g} h without a message from the human'
            if cap else f'unattended cap: none (solve.json allowed-scope.{KEY})')
    if solve.get('allowed-scope', RETIRED, default=None):
        line += (f'; allowed-scope.{RETIRED} no longer caps anything, remove '
                 'it')
    return line
