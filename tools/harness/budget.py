"""The budget in solve.json allowed-scope.budget, enforced.

  "allowed-scope": {"budget": {"max-sessions": 10, "max-gpu-hours": 40}}

These are caps on the whole task, not on one sitting: how many agent
sessions (attended or not) and how many GPU hours the human grants it.

`max-sessions` caps the sessions of the task: the larger of the sessions that
ended (rows of session_stats.csv) and the sessions that started before the
current one (.harness/session-starts.log, written by `harness session
start` and the Claude Code SessionStart hook). Once the cap is reached, a
new session is told to write its state and stop, and `icon build` and
`icon run` refuse. Under opencode nothing starts or ends a session for the
agent: a session that runs neither `harness session start` nor `harness
session end` is not counted.

`max-gpu-hours` caps the wall-clock hours of runs of GPU builds recorded in
lab_record/runs/, the elapsed time of a run still going included. It is
checked when a run is launched, so the last run can overshoot by its own
length: `run.timeout-s` bounds that. Once reached, `icon run` refuses a GPU
run (a CPU run still starts).

A cap that is absent, null or 0 is no cap; a negative or non-numeric cap is
an error, and so are the keys' earlier names (`sessions`, `gpu-hours`), so
an old solve.json cannot silently run uncapped. Raising a cap is the human's call: they edit solve.json.
"""
import datetime
from pathlib import Path

from harness import HarnessError, registry, util

STATS = 'session_stats.csv'


SESSIONS = 'max-sessions'
GPU_HOURS = 'max-gpu-hours'
RENAMED = {'sessions': SESSIONS, 'gpu-hours': GPU_HOURS}


def _cap(solve, key):
    budget = solve.budget
    for old, new in RENAMED.items():
        if old in budget:
            raise HarnessError(
                f'solve.json allowed-scope.budget.{old} is now called '
                f'{new}: rename the key')
    value = budget.get(key)
    if value in (None, '', 0):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError) as e:
        raise HarnessError(f'solve.json allowed-scope.budget.{key}: a number, '
                           f'not {value!r}') from e
    if value < 0:
        raise HarnessError(f'solve.json allowed-scope.budget.{key}: {value:g} '
                           'is negative; use 0 or null for no cap')
    return value


STARTS = 'session-starts.log'


def record_start(root, session_id):
    """Notes that a session started (once per id)."""
    path = Path(root) / '.harness' / STARTS
    if session_id and session_id not in _started(root):
        path.parent.mkdir(exist_ok=True)
        with open(path, 'a') as f:
            f.write(session_id + '\n')


def _started(root):
    try:
        return (Path(root) / '.harness' / STARTS).read_text().split()
    except OSError:
        return []


def sessions_used(root):
    """Sessions before the current one: ended ones (session_stats.csv) or
    started ones (the starts log), whichever is more."""
    root = Path(root)
    ended = {r.get('session_id') for r in registry.rows(root / STATS)}
    current = (util.read_json(root / '.harness' / 'session.json', {})
               or {}).get('id')
    earlier = set(_started(root)) | ended
    if current not in ended:
        earlier.discard(current)
    return max(len(ended), len(earlier))


def _elapsed_s(status):
    """Seconds a job that is still running has run."""
    try:
        since = datetime.datetime.strptime(
            status.get('updated', ''), '%Y-%m-%dT%H:%M:%SZ').replace(
                tzinfo=datetime.timezone.utc)
    except ValueError:
        return 0.0
    now = datetime.datetime.now(datetime.timezone.utc)
    return max(0.0, (now - since).total_seconds())


def _is_gpu_run(run_dir):
    job = util.read_json(run_dir / 'job.json', {})
    kind = job.get('build_kind') or (job.get('build') or {}).get('kind')
    return bool(job) and kind != 'cpu'


def gpu_hours_used(solve):
    """Wall-clock hours of the recorded runs of GPU builds, the elapsed
    time of a run still going included."""
    total = 0.0
    runs_dir = solve.runs_dir
    if not runs_dir.is_dir():
        return 0.0
    for run_dir in runs_dir.iterdir():
        if not run_dir.is_dir() or not _is_gpu_run(run_dir):
            continue
        status = util.read_json(run_dir / 'status.json', {})
        if status.get('state') == 'running':
            total += _elapsed_s(status)
            continue
        try:
            total += float(status.get('wall_s') or 0)
        except (TypeError, ValueError):
            continue
    return total / 3600.0


def status(solve):
    """{key: (used, cap)} for every cap that is set."""
    out = {}
    cap = _cap(solve, SESSIONS)
    if cap is not None:
        out[SESSIONS] = (sessions_used(solve.root), cap)
    cap = _cap(solve, GPU_HOURS)
    if cap is not None:
        out[GPU_HOURS] = (round(gpu_hours_used(solve), 2), cap)
    return out


def exhausted(solve, gpu=True):
    """Text naming the caps reached, or ''. `gpu=False` ignores gpu-hours
    (a CPU run or a build uses none)."""
    reached = []
    for key, (used, cap) in status(solve).items():
        if key == GPU_HOURS and not gpu:
            continue
        if used >= cap:
            reached.append(f'{key} {used:g} of {cap:g}')
    return ', '.join(reached)


def check(solve, gpu=True, what='this job'):
    """Raises when a cap that applies to `what` is reached."""
    reached = exhausted(solve, gpu)
    if reached:
        raise HarnessError(
            f'budget reached ({reached}, solve.json allowed-scope.budget): '
            f'{what} is refused. Write lab_record/STATE.md and end the '
            'session (AGENTS.md hard rule 6); raising the budget is the '
            "human's call.")


def summary(solve):
    """One line for the session start."""
    try:
        caps = status(solve)
    except HarnessError as e:
        return str(e)
    if not caps:
        return 'budget: no caps set in allowed-scope.budget'
    parts = [f'{key} {used:g}/{cap:g}' for key, (used, cap) in caps.items()]
    reached = exhausted(solve)
    text = 'budget: ' + ', '.join(parts)
    if reached:
        text += ('. BUDGET REACHED: icon build and run refuse; write '
                 'STATE.md and end the session')
    return text
