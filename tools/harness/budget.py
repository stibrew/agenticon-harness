"""The budget in solve.json allowed-scope.budget, enforced.

  "allowed-scope": {"budget": {"sessions": 10, "gpu-hours": 40}}

`sessions` caps the sessions recorded in session_stats.csv: once that many
have ended, a new session is told to write its state and stop, and `icon
build` and `icon run` refuse. `gpu-hours` caps the wall-clock hours of runs
of GPU builds recorded in lab_record/runs/: once reached, `icon run` refuses
a GPU run (a CPU run still starts). A cap that is absent, null or 0 is no
cap. Raising a cap is the human's call: they edit solve.json.
"""
from pathlib import Path

from harness import HarnessError, registry, util

STATS = 'session_stats.csv'


def _cap(solve, key):
    value = solve.budget.get(key)
    if value in (None, '', 0):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError) as e:
        raise HarnessError(f'solve.json allowed-scope.budget.{key}: a number, '
                           f'not {value!r}') from e
    return value if value > 0 else None


def sessions_used(root):
    """Sessions that have ended (rows of session_stats.csv)."""
    return len(registry.rows(Path(root) / STATS))


def _is_gpu_run(run_dir):
    job = util.read_json(run_dir / 'job.json', {})
    kind = job.get('build_kind') or (job.get('build') or {}).get('kind')
    return bool(job) and kind != 'cpu'


def gpu_hours_used(solve):
    """Wall-clock hours of the recorded runs of GPU builds."""
    total = 0.0
    runs_dir = solve.runs_dir
    if not runs_dir.is_dir():
        return 0.0
    for run_dir in runs_dir.iterdir():
        if not run_dir.is_dir() or not _is_gpu_run(run_dir):
            continue
        status = util.read_json(run_dir / 'status.json', {})
        try:
            total += float(status.get('wall_s') or 0)
        except (TypeError, ValueError):
            continue
    return total / 3600.0


def status(solve):
    """{key: (used, cap)} for every cap that is set."""
    out = {}
    cap = _cap(solve, 'sessions')
    if cap is not None:
        out['sessions'] = (sessions_used(solve.root), cap)
    cap = _cap(solve, 'gpu-hours')
    if cap is not None:
        out['gpu-hours'] = (round(gpu_hours_used(solve), 2), cap)
    return out


def exhausted(solve, gpu=True):
    """Text naming the caps reached, or ''. `gpu=False` ignores gpu-hours
    (a CPU run or a build uses none)."""
    reached = []
    for key, (used, cap) in status(solve).items():
        if key == 'gpu-hours' and not gpu:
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
