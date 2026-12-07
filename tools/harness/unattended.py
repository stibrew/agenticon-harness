"""The one cap on an agent: how much it may do without a human.

  "allowed-scope": {"unattended": {"max-sessions": 3, "max-gpu-hours": 4}}

The caps count work, not wall-clock time: hours the human is away while
nothing runs cost nothing. Counted since the human last sent a message
(Claude Code's UserPromptSubmit hook writes .harness/last-human.json):

- max-sessions: agent sessions started after that message (SessionStart; a
  compaction or a resume of the same session is not a new one). The session
  the human wrote in does not count; 3 allows three more.
- max-gpu-hours: wall-clock hours of runs of GPU builds inside the window,
  the elapsed part of a run still going included.

A prompt is the human's unless the agent was launched with
AGENTICON_AUTOPILOT=1 in its environment, which a script that starts
`claude -p` in a loop sets: its prompts are the script's. Once a cap is
reached, the PreToolUse hook denies every tool call except writing
lab_record/*.md, so the agent can save its state and stop. The human's next
message restarts the count. Absent, null or 0 is no cap.

opencode has no hooks: nothing records the human or a session there, so
only `icon run` checks max-gpu-hours, counted over the whole task.
"""
import datetime
import json
import os
import time

from harness import HarnessError, util
from harness.config import Solve, state_dir

KEY = 'unattended'
SESSIONS = 'max-sessions'
GPU_HOURS = 'max-gpu-hours'
CLOCK = 'last-human.json'
STARTS = 'session-starts.jsonl'
AUTOPILOT = 'AGENTICON_AUTOPILOT'
# allowed-scope keys of earlier versions: a file that still has them is told
# at session start that they no longer cap anything.
RETIRED = ('budget',)


def caps(solve):
    """{key: cap} for every cap that is set."""
    block = solve.get('allowed-scope', KEY, default=None) or {}
    if not isinstance(block, dict):
        raise HarnessError(f'solve.json allowed-scope.{KEY}: an object with '
                           f'{SESSIONS} and {GPU_HOURS}, not {block!r}')
    out = {}
    for key in (SESSIONS, GPU_HOURS):
        value = block.get(key)
        if value in (None, '', 0):
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or value < 0:
            raise HarnessError(f'solve.json allowed-scope.{KEY}.{key}: a '
                               f'positive number, not {value!r}')
        out[key] = float(value)
    return out


def human_seen(root, now=None):
    """The human sent a message: the count starts again."""
    if os.environ.get(AUTOPILOT):
        return
    util.write_json(state_dir(root) / CLOCK, {
        'ts': time.time() if now is None else now, 'at': util.utc_now()})


def since(root):
    """When the human was last seen (epoch seconds), or 0 if never."""
    data = util.read_json(state_dir(root) / CLOCK) or {}
    try:
        return float(data.get('ts', 0))
    except (TypeError, ValueError):
        return 0.0


def session_started(root, session_id, source='', now=None):
    """Notes a session start, once per session id; a compaction is not a
    new session."""
    if not session_id or source == 'compact':
        return
    if session_id in {s for s, _ in _starts(root)}:
        return
    with open(state_dir(root) / STARTS, 'a') as f:
        f.write(json.dumps({'id': session_id,
                            'ts': time.time() if now is None else now})
                + '\n')


def _starts(root):
    try:
        lines = (state_dir(root) / STARTS).read_text().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            data = json.loads(line)
            out.append((data['id'], float(data['ts'])))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def sessions_used(root):
    """Sessions started since the human was last seen, the current one
    included."""
    start = since(root)
    return len({s for s, ts in _starts(root) if ts >= start})


def _ts(text):
    try:
        return datetime.datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ').replace(
            tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _is_gpu_run(run_dir):
    job = util.read_json(run_dir / 'job.json', {}) or {}
    kind = job.get('build_kind') or (job.get('build') or {}).get('kind')
    return bool(job) and kind != 'cpu'


def gpu_hours_used(solve, start=0.0, now=None):
    """Wall-clock hours of runs of GPU builds after `start` (epoch seconds),
    the elapsed part of a run still going included."""
    now = time.time() if now is None else now
    runs_dir = solve.runs_dir
    if not runs_dir.is_dir():
        return 0.0
    total = 0.0
    for run_dir in runs_dir.iterdir():
        if not run_dir.is_dir() or not _is_gpu_run(run_dir):
            continue
        status = util.read_json(run_dir / 'status.json', {}) or {}
        updated = _ts(status.get('updated'))
        if updated is None:
            continue
        if status.get('state') == 'running':
            begin, end = updated, now
        else:
            try:
                wall = float(status.get('wall_s') or 0)
            except (TypeError, ValueError):
                continue
            begin, end = updated - wall, updated
        total += max(0.0, end - max(begin, start))
    return total / 3600.0


def status(root, solve=None):
    """{key: (used, cap)} for every cap that is set."""
    solve = solve or Solve.load(root)
    out = {}
    for key, cap in caps(solve).items():
        if key == SESSIONS:
            out[key] = (sessions_used(root), cap)
        else:
            out[key] = (round(gpu_hours_used(solve, since(root)), 2), cap)
    return out


def _over(used_caps):
    over = []
    for key, (used, cap) in used_caps.items():
        if (used > cap) if key == SESSIONS else (used >= cap):
            over.append(f'{key} {used:g} of {cap:g}')
    return over


def reached(root):
    """Text for a denial once a cap is reached, else ''."""
    try:
        over = _over(status(root))
    except HarnessError:
        return ''
    if not over:
        return ''
    return ('[agenticon] Denied: the agent has used its unattended allowance '
            f'({", ".join(over)}, solve.json allowed-scope.{KEY}) since the '
            "human's last message. Only writes to lab_record/*.md are "
            'allowed: write lab_record/STATE.md (status, next step, needs '
            'human) and stop. A message from the human restarts the count.')


def check_run(solve, gpu):
    """Raises when a GPU run would start past max-gpu-hours: the check that
    also holds under opencode, where no hook runs."""
    cap = caps(solve).get(GPU_HOURS)
    if not gpu or cap is None:
        return
    used = gpu_hours_used(solve, since(solve.root))
    if used >= cap:
        raise HarnessError(
            f'unattended {GPU_HOURS} reached ({used:.2f} of {cap:g} h, '
            f'solve.json allowed-scope.{KEY}): a GPU run is refused until '
            'the human sends a message. Write lab_record/STATE.md and stop.')


def summary(root):
    """One line for the session start."""
    try:
        solve = Solve.load(root)
        used_caps = status(root, solve)
    except HarnessError as e:
        return str(e)
    if used_caps:
        line = ('unattended allowance since the human last wrote: '
                + ', '.join(f'{key} {used:g}/{cap:g}'
                            for key, (used, cap) in used_caps.items()))
        if _over(used_caps):
            line += '. REACHED: write STATE.md and stop'
    else:
        line = f'unattended allowance: no caps (solve.json allowed-scope.{KEY})'
    old = [k for k in RETIRED
           if solve.get('allowed-scope', k, default=None) is not None]
    if old:
        line += ('; ' + ', '.join(f'allowed-scope.{k}' for k in old)
                 + f' no longer caps anything, use allowed-scope.{KEY}')
    return line
