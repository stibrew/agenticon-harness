"""ICON build, experiment generation, runs and status on the GB10 scripts.

Builds and runs are jobs: a directory with job.json, status.json and a log.
A job runs in a detached process (harness.runner) so that it outlives the
agent session that started it.
"""
import getpass
import hashlib
import os
import shlex
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from harness import (HarnessError, budget, components, gitutil, machine,
                     mkexp, registry, timers, util)
from harness.config import (BUILD_RUN_DIR, EXPERIMENTS_DIR, TOOLS_DIR,
                            state_dir)
from harness.gpu import GpuSampler
from harness.lock import Lock
from verification import integrity, logcheck, namelist

BUILD_COLUMNS = registry.BUILD_COLUMNS
SPAWN_WAIT_S = 15
# Build steps that (re)link the executable of a build kind.
OUTPUT_GLOBS = ('outdata/*.zarr', 'outdata/*.nc', 'outdata/**/*.nc',
                'work/*.nc')
# How often a running job proves it is alive by touching the machine lock.
HEARTBEAT_INTERVAL_S = 15.0


class Heartbeat:
    """Touches the machine lock while a job runs, until stopped.

    A job that hangs keeps its pid alive; the heartbeat is what lets a later
    session tell "still working" from "wedged".
    """

    def __init__(self, lock, interval=None):
        self.lock = lock
        # Resolve at construction so the interval can be tuned (tests) or
        # changed without reimporting the module.
        self.interval = HEARTBEAT_INTERVAL_S if interval is None else interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while not self._stop.is_set():
            self.lock.heartbeat()
            self._stop.wait(self.interval)

    def start(self):
        self.lock.heartbeat()
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=self.interval + 5)


def _job_timeout(solve, kind):
    """Wall-clock limit for a job in seconds, or None.

    solve.json <kind>.timeout-s (0 or absent disables). A hung ICON run or
    build must not hold the machine lock forever.
    """
    value = solve.get(kind, 'timeout-s')
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    return seconds if seconds > 0 else None


def _run_command(cmd, log_fh, cwd, timeout_s, on_signal, env=None):
    """Runs cmd in its own process group, bounded by timeout_s.

    Returns the exit code. On timeout the whole process group is killed and a
    non-zero code is returned so the job is recorded failed. SIGTERM/SIGINT
    while waiting kill the group (the handler reads the live proc from
    on_signal) and release the lock before the process exits.
    """
    proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT,
                            cwd=cwd, env=env, start_new_session=True)
    if on_signal is not None:
        on_signal['proc'] = proc
    try:
        return proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        raise HarnessError(f'job timed out after {timeout_s:.0f}s: '
                           f'{" ".join(map(str, cmd))}')
    except BaseException:
        _kill_group(proc)
        raise
    finally:
        if on_signal is not None:
            on_signal.pop('proc', None)


# How long a killed job's process group gets to exit on SIGTERM before
# SIGKILL. Short: the group is already being torn down and the machine lock
# must be released promptly.
KILL_GRACE_S = 10.0


def _kill_group(proc, grace=KILL_GRACE_S):
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def _install_signal_handlers(lock, owner, proc_holder, heartbeat=None):
    """Releases the lock and exits on SIGTERM/SIGINT.

    Python runs a signal handler only between bytecodes, so a handler cannot
    rely on a clean exception unwinding through subprocess.wait. It kills the
    child group (from proc_holder), stops the heartbeat, releases the lock
    itself, then exits. Releasing here as well as in the caller's finally is
    harmless: release is idempotent.
    """
    def handler(signum, _frame):
        proc = proc_holder.get('proc')
        if proc is not None:
            _kill_group(proc)
        if heartbeat is not None:
            heartbeat.stop()
        lock.release(owner)
        raise SystemExit(128 + signum)
    previous = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        previous[sig] = signal.getsignal(sig)
        signal.signal(sig, handler)
    return previous


def _restore_signal_handlers(previous):
    for sig, old in previous.items():
        signal.signal(sig, old)



def lock(solve):
    return Lock(state_dir(solve.root) / 'lock')


def source_state(src):
    return gitutil.source_state(src)


def _check_branch(solve, state):
    wanted = solve.icon_branch
    if wanted and state['branch'] != wanted:
        print(f"[agenticon] warning: ICON checkout is on '{state['branch']}', "
              f"solve.json names '{wanted}'", file=sys.stderr)


# How often a queued job retries the machine lock.
LOCK_POLL_S = 5.0


def _acquire_or_fail(solve, lk, owner, job_dir):
    """Takes the machine lock, queueing behind the holder; False on timeout.

    A job started while another holds the lock waits for it (state "queued")
    instead of dying silently, up to run-gate lock-wait-s. On timeout the job
    is marked failed with the reason, so `icon run --wait` and `icon status`
    report it, and the caller returns non-zero.
    """
    timeout_s = float(solve.run_gate.get('lock-wait-s', 7200))

    def queued(holder):
        set_status(job_dir, 'queued', pid=os.getpid(),
                   waiting_for=(holder or {}).get('owner', ''))
        print(f"[agenticon] {owner}: machine lock held by "
              f"{(holder or {}).get('owner', '?')}; queued (up to "
              f"{timeout_s:g}s)", file=sys.stderr, flush=True)

    try:
        lk.acquire_wait(owner, timeout_s, LOCK_POLL_S, queued)
        return True
    except HarnessError as e:
        set_status(job_dir, 'failed', error=str(e))
        print(f'[agenticon] {owner}: {e}', file=sys.stderr, flush=True)
        return False


def set_status(job_dir, state, **extra):
    data = util.read_json(job_dir / 'status.json', {})
    data.update({'state': state, 'updated': util.utc_now()}, **extra)
    util.write_json(job_dir / 'status.json', data)


def _process_group_alive(pid):
    """True if a live process still belongs to pid's process group.

    The runner is started with start_new_session=True, so its pid is the
    process-group id of the job. A runner whose own pid is gone but whose
    group lives on (an orphaned mpirun/icon) is not a lost job.
    """
    if not pid:
        return False
    try:
        pgid = os.getpgid(int(pid))
    except (ProcessLookupError, PermissionError, OSError):
        return False
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / 'stat').read_text()
        except OSError:
            continue
        rest = stat.rsplit(')', 1)[1].split()
        if len(rest) >= 3 and int(rest[2]) == pgid:
            return True
    return False


def job_status(job_dir, lock_holder=None):
    data = util.read_json(job_dir / 'status.json', {})
    if data.get('state') not in ('running', 'queued'):
        return data
    pid = data.get('pid')
    if util.pid_alive(pid):
        return data
    if data['state'] == 'queued':
        # A queued runner never held the lock: a dead one is simply stale.
        data['state'] = 'stale'
        return data
    # The recorded pid is gone. If the machine lock is still held by this
    # job's owner, or the process group lives on, the job is not lost.
    owner = Path(job_dir).name
    if lock_holder and owner in str(lock_holder.get('owner', '')):
        return data
    if _process_group_alive(pid):
        return data
    data['state'] = 'stale'
    return data


# --- build -----------------------------------------------------------------

def env_dir_for(solve, name=''):
    """An existing build environment: `name`, or the default one."""
    path = solve.env_dir(name)
    if name and not path.is_dir():
        raise HarnessError(f'no build environment {name!r}; have: '
                           f"{', '.join(solve.env_names()) or 'none'}")
    return path


BUILD_OPTION_KEYS = ('fcflags', 'cflags', 'cxxflags', 'configure_args')
_OPTION_ENV = {'fcflags': 'ICON_FCFLAGS_EXTRA', 'cflags': 'ICON_CFLAGS_EXTRA',
               'cxxflags': 'ICON_CXXFLAGS_EXTRA'}


def build_options_path(env_dir):
    return Path(env_dir) / 'harness' / 'build-options.json'


def build_options(env_dir, given=None):
    """The environment's compiler and configure options, fixed at its first
    build.

    given: {'fcflags', 'cflags', 'cxxflags': str, 'configure_args': [str]},
    each appended to what the configure wrapper sets. An environment keeps
    the options of its first build: a later build without options reuses
    them (a rebuild never silently drops -Mnofma), and one with different
    options is refused, because its runs would then mix two builds. Other
    options need another environment (icon build --env NAME).
    """
    given = {k: v for k, v in (given or {}).items()
             if k in BUILD_OPTION_KEYS and v}
    stored = util.read_json(build_options_path(env_dir), None)
    if stored is None:
        return given
    if given and given != stored:
        raise HarnessError(f'{env_dir} was built with {stored}, not {given}; '
                           'build another environment (--env NAME)')
    return stored


def prepare_build(solve, step='all', jobs=None, unified_mem=False,
                  gpu_target='', skip_hiopy=False, skip_source=False,
                  env_dir=None, options=None):
    src = solve.require_icon()
    budget.check(solve, gpu=False, what='a build')
    env_dir = env_dir or solve.icon_env_dir
    options = build_options(env_dir, options)
    state = source_state(src)
    _check_branch(solve, state)
    build_id = f'build-{util.stamp()}'
    job_dir = solve.builds_dir / build_id
    job_dir.mkdir(parents=True, exist_ok=True)
    env = {'ICON_SRC': str(src), 'ICON_ENV_DIR': str(env_dir)}
    if jobs:
        env['BUILD_JOBS'] = str(jobs)
    if unified_mem:
        env['UNIFIED_MEM'] = '1'
    if gpu_target:
        env['GPU_TARGET'] = gpu_target
    if skip_hiopy:
        env['SKIP_HIOPY'] = '1'
    if skip_source:
        env['SKIP_SOURCE'] = '1'
    for key, var in _OPTION_ENV.items():
        if options.get(key):
            env[var] = options[key]
    if options.get('configure_args'):
        env['ICON_CONFIGURE_EXTRA'] = shlex.join(options['configure_args'])
    job = {'kind': 'build', 'id': build_id, 'step': step, 'env': env,
           'cwd': str(src), 'env_dir': str(env_dir),
           'cmd': [str(BUILD_RUN_DIR / 'build-icon.sh'), '-m',
                   str(solve.machine_dir), '-d', str(env_dir), step],
           'kinds': solve.machine_profile['kinds'],
           'options': options, 'created': util.utc_now(),
           'platform': machine.platform(solve.icon_machine), **state}
    if state['source_dirty'] == 'yes':
        (job_dir / 'source.diff').write_text(gitutil.diff(src))
    util.write_json(job_dir / 'job.json', job)
    return job_dir, job


def execute_build(solve, job_dir):
    job = util.read_json(job_dir / 'job.json')
    lk = lock(solve)
    owner = f"build:{job['id']}"
    if not _acquire_or_fail(solve, lk, owner, job_dir):
        return 1
    log = job_dir / 'build.log'
    heartbeat = Heartbeat(lk)
    holder = {}
    previous = _install_signal_handlers(lk, owner, holder, heartbeat)
    t0 = time.time()
    rc = 1
    error = ''
    try:
        set_status(job_dir, 'running', pid=os.getpid(), log=str(log))
        heartbeat.start()
        with open(log, 'w') as f:
            rc = _run_command(job['cmd'], f, job['cwd'],
                              _job_timeout(solve, 'build'), holder,
                              env={**os.environ, **job['env']})
    except HarnessError as e:
        error = str(e)
        rc = 1
    finally:
        heartbeat.stop()
        _restore_signal_handlers(previous)
        lk.release(owner)
    duration = round(time.time() - t0)
    status = 'finished' if rc == 0 else 'failed'
    extra = {'rc': rc, 'duration_s': duration}
    if error:
        extra['error'] = error
    set_status(job_dir, status, **extra)
    registry.ensure_header(solve.builds_registry, BUILD_COLUMNS)
    registry.append(solve.builds_registry, {
        'build_id': job['id'], 'recorded_utc': util.utc_now(),
        'step': job['step'], 'git_commit': job['git_commit'],
        'source_dirty': job['source_dirty'], 'branch': job['branch'],
        'env_dir': job['env_dir'], 'duration_s': duration, 'status': status,
        'log': str(log)})
    if rc == 0:
        if job.get('options'):
            util.write_json(build_options_path(job['env_dir']), job['options'])
        _stamp_builds(job_dir, job)
    return rc


def stamp_path(env_dir, kind):
    return Path(env_dir) / 'harness' / f'build-{kind}.json'


def _stamp_builds(job_dir, job):
    """Records which source and flags each rebuilt executable comes from.

    Runs take their provenance from this stamp, not from the checkout: with
    --env an older environment's binary runs while another commit is checked out
    (icon-land-port: runs ...20261015T134156Z ff. recorded 12ff504, binary
    d9f6e26).
    """
    diff = job_dir / 'source.diff'
    kinds = job.get('kinds') or ('cpu', 'gpu')
    for kind in kinds if job['step'] == 'all' else \
            [k for k in kinds if k == job['step']]:
        build = mkexp.find_build(job['env_dir'], kind)
        if build is None or not (build / 'bin' / 'icon').is_file():
            continue
        util.write_json(stamp_path(job['env_dir'], kind), {
            'build_id': job['id'], 'kind': kind, 'build_dir': str(build),
            'git_commit': job['git_commit'],
            'source_dirty': job['source_dirty'], 'branch': job['branch'],
            'source_diff': str(diff) if diff.is_file() else '',
            'flags': machine.build_flags(build), 'stamped': util.utc_now()})


def build_stamp(env_dir, kind):
    return util.read_json(stamp_path(env_dir, kind), {}) if kind else {}


# --- experiment ------------------------------------------------------------

def resolve_config(solve, config=None, layout='processes'):
    """A config name or path -> the mkexp config file.

    Names are looked up in tools/build_and_run_icon/experiments, under
    legacy/ first for an ICON older than cfff867f1d. A trailing
    _<machine> is dropped, so the experiment id names its config too.
    """
    name = config or solve.icon_experiment
    if not name:
        raise HarnessError('no experiment given and solve.json '
                           'icon.experiment is empty')
    path = Path(name)
    if path.is_file():
        return path.resolve()
    name = name.removesuffix('.config').removesuffix(f'_{solve.icon_machine}')
    dirs = [EXPERIMENTS_DIR / 'legacy'] if layout == 'hybrid' else []
    for directory in dirs + [EXPERIMENTS_DIR]:
        candidate = directory / f'{name}.config'
        if candidate.is_file():
            return candidate.resolve()
    raise HarnessError(f'experiment config {name!r} not found in '
                       f'{EXPERIMENTS_DIR}')


def generate_experiment(solve, config=None, overrides=(), build='',
                        env_dir=None):
    """Runs mkexp for the config against this build; returns (exp_id, scripts).

    The experiment id is <config>_<machine> unless EXP_ID is given, and the
    machine profile's mkexp environment replaces the config's ENVIRONMENT.
    """
    src = solve.require_icon()
    env_dir = env_dir or solve.icon_env_dir
    profile = solve.machine_profile
    build = build or profile['kinds'][0]
    build_dir = mkexp.find_build(env_dir, build)
    if build_dir is None:
        raise HarnessError(f'no {build} build under {env_dir}/build_dir; '
                           'run icon build first')
    setup = build_dir / 'run' / 'SETUP.config'
    if not setup.is_file():
        raise HarnessError(f'{setup} missing; that build was never configured')
    setup_src = Path(mkexp.setup_value(setup, 'abs_top_srcdir') or src)
    layout = mkexp.run_layout(setup_src)
    machine_env = solve.machine_dir
    if layout == 'hybrid':
        if not profile.get('legacy'):
            raise HarnessError(f'{setup_src} uses the run layout before '
                               f'cfff867f1d (icon-2026.10); machine '
                               f'{solve.icon_machine} supports only the newer')
        machine_env = machine_env / 'legacy'
    cfg_path = resolve_config(solve, config, layout)
    mkexp_bin = setup_src / 'utils' / 'mkexp' / 'mkexp'
    if not os.access(mkexp_bin, os.X_OK):
        raise HarnessError(f'{mkexp_bin} missing: the ICON tree needs '
                           '`git submodule update --init utils/mkexp`')
    overlay = env_dir / 'harness'
    ov = mkexp.parse_overrides(overrides)
    suffix = f'_{solve.icon_machine}'
    exp = ov.get('EXP_ID') or cfg_path.stem + (
        '' if cfg_path.stem.endswith(suffix) else suffix)
    cfg = mkexp.prepare_config(cfg_path, env_dir, overlay / f'{exp}.config',
                               profile['environment'])
    mkexp.prepare_environment(machine_env, overlay, env_dir, {
        'cpus': os.cpu_count(), 'input_root': solve.icon_input_root})
    default_env = (src / 'experiments').resolve()
    if env_dir.resolve() != default_env and 'MODEL_ROOT' not in ov:
        ov['MODEL_ROOT'] = str(env_dir / exp)
    env = {**os.environ,
           'USER': os.environ.get('USER') or getpass.getuser(),
           'MKEXP_PATH': f"{overlay}:{EXPERIMENTS_DIR}:{build_dir / 'run'}"}
    cmd = [str(mkexp_bin), str(cfg)] + [f'{k}={v}' for k, v in ov.items()]
    print('+ ' + ' '.join(cmd))
    result = subprocess.run(cmd, cwd=build_dir / 'run', env=env,
                            capture_output=True, text=True)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    if result.returncode:
        raise HarnessError(f'mkexp failed with exit code {result.returncode}')
    # mkexp wrote this generation under MODEL_ROOT (set above unless the env
    # is ICON's own experiments/). Searching anywhere else could register an
    # older run's scripts, and repeats or ensemble members of one EXP_ID kept
    # apart by MODEL_ROOT would then overwrite each other's outputs.
    if 'MODEL_ROOT' in ov:
        roots = [Path(ov['MODEL_ROOT']) / exp, Path(ov['MODEL_ROOT'])]
    else:
        roots = [env_dir / exp, env_dir / exp / exp, src / 'experiments' / exp]
    scripts = _find_scripts(exp, roots)
    values = {**mkexp.top_level_values(cfg), **ov,
              'scripts_dir': str(scripts) if scripts else '',
              'config': str(cfg), 'build_kind': build, 'layout': layout,
              'generated': util.utc_now()}
    util.write_json(overlay / f'{exp}.values.json', values)
    if scripts is None:
        raise HarnessError(f'mkexp ran but {exp}.run_start was not found '
                           f'under {env_dir}; check its output above')
    return exp, scripts


def _find_scripts(exp, roots):
    found = [r / 'scripts' for r in roots
             if (r / 'scripts' / f'{exp}.run_start').is_file()]
    if not found:
        return None
    return max(found, key=lambda p: (p / f'{exp}.run_start').stat().st_mtime)


def experiment_values(solve, exp, env_dir=None):
    env_dir = env_dir or solve.icon_env_dir
    return util.read_json(env_dir / 'harness' / f'{exp}.values.json', {})


# --- run -------------------------------------------------------------------

def prepare_run(solve, exp, change, previous='', notes='', pre=False,
                sample_interval=2.0, env_dir=None):
    src = solve.require_icon()
    env_dir = env_dir or solve.icon_env_dir
    values = experiment_values(solve, exp, env_dir)
    budget.check(solve, gpu=values.get('build_kind') != 'cpu',
                 what=f'a run of {exp}')
    scripts = Path(values.get('scripts_dir') or env_dir / exp / 'scripts')
    run_start = scripts / f'{exp}.run_start'
    if not run_start.is_file():
        raise HarnessError(f'{run_start} not found; run icon experiment '
                           f'{exp} first')
    state, build = _run_provenance(src, env_dir, values.get('build_kind'))
    _check_branch(solve, state)
    run_id = registry.new_run_id(solve.get('name') or exp)
    run_dir = solve.runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    previous = previous or registry.last_run_id(solve.registry)
    time_step = next((_try(mkexp.duration_seconds, values[k]) for k in
                      ('ATMO_TIME_STEP', 'OCEAN_TIME_STEP') if values.get(k)),
                     None)
    simulated = mkexp.simulated_seconds(values)
    job = {'kind': 'run', 'run_id': run_id, 'exp_id': exp, 'change': change,
           'previous_run': previous, 'notes': notes, **state,
           'scripts_dir': str(scripts), 'run_start': str(run_start),
           'pre_script': str(scripts / f'{exp}.pre') if pre else '',
           'exp_root': str(scripts.parent), 'env_dir': str(env_dir),
           'sim_start': values.get('INITIAL_DATE', ''),
           'time_step_s': time_step, 'simulated_s': simulated,
           'dataset': _dataset(values), 'sample_interval': sample_interval,
           'build': build, 'build_kind': values.get('build_kind', ''),
           'created': util.utc_now(),
           'platform': machine.platform(solve.icon_machine)}
    if build.get('source_diff') and Path(build['source_diff']).is_file():
        (run_dir / 'source.diff').write_text(
            Path(build['source_diff']).read_text())
    elif state['source_dirty'] == 'yes' and not build:
        (run_dir / 'source.diff').write_text(gitutil.diff(src))
    util.write_json(run_dir / 'job.json', job)
    return run_dir, job


def _run_provenance(src, env_dir, kind):
    """(commit state, build record) of the executable the run will use."""
    checkout = source_state(src)
    stamp = build_stamp(env_dir, kind)
    if not stamp:
        print(f'[agenticon] warning: no build stamp for {kind or "this"} build '
              f'in {env_dir}; provenance taken from the checkout. Rebuild, '
              'or regenerate the experiment with icon experiment, to record '
              'the executable\'s source.', file=sys.stderr)
        return checkout, {}
    if stamp['git_commit'] != checkout['git_commit']:
        print(f"[agenticon] note: the {kind} executable is from "
              f"{stamp['git_commit']}, the checkout is at "
              f"{checkout['git_commit']}; the run is recorded as "
              f"{stamp['git_commit']}", file=sys.stderr)
    state = {k: stamp[k] for k in ('git_commit', 'source_dirty', 'branch')}
    build = {k: stamp.get(k) for k in ('build_id', 'kind', 'flags',
                                       'source_diff')}
    return state, {**build, 'checkout_commit': checkout['git_commit']}


def _try(func, value):
    try:
        return func(value)
    except ValueError:
        return None


def _dataset(values):
    """Grid label of the experiment, e.g. atm:R02B04/oce:R02B04. JSBACH runs
    on the atmosphere grid."""
    return '/'.join(f'{short}:{values[key]}' for short, key in (
        ('atm', 'ATMO_GRID_TYPE'), ('oce', 'OCEAN_GRID_TYPE'))
        if values.get(key))


def execute_run(solve, run_dir):
    job = util.read_json(run_dir / 'job.json')
    log = run_dir / 'run.log'
    lk = lock(solve)
    owner = f"run:{job['run_id']}"
    if not _acquire_or_fail(solve, lk, owner, run_dir):
        # Registered so `icon status` and runs.csv show the run that never
        # started; no summary, outputs or namelists (they would be another
        # run's).
        registry.append(solve.registry, {
            'run_id': job['run_id'], 'recorded_utc': util.utc_now(),
            'exp_id': job['exp_id'], 'status': 'failed',
            'change': job['change'], 'previous_run': job['previous_run'],
            'git_commit': job['git_commit'],
            'source_dirty': job['source_dirty'],
            'sim_start': job['sim_start'],
            'record': os.path.relpath(run_dir, solve.root),
            'notes': 'did not start: machine lock wait timed out'})
        return 1
    sampler = GpuSampler(job.get('sample_interval', 2.0),
                         run_dir / 'gpu_samples.csv') if uses_gpu(job) else None
    load_sampler = machine.LoadSampler(job.get('sample_interval', 2.0))
    heartbeat = Heartbeat(lk)
    holder = {}
    previous = _install_signal_handlers(lk, owner, holder, heartbeat)
    t0 = time.time()
    rc = None
    error = ''
    gate = {}
    try:
        set_status(run_dir, 'running', pid=os.getpid(), log=str(log))
        heartbeat.start()
        gate = _gate(solve, job)
        set_status(run_dir, 'running', **gate)
        t0 = time.time()
        if sampler:
            sampler.start()
        load_sampler.start()
        timeout_s = _job_timeout(solve, 'run')
        with open(log, 'w') as f:
            if job.get('pre_script'):
                rc = _run_command([job['pre_script'], '--destructive'], f,
                                  job['scripts_dir'], timeout_s, holder)
            if not rc:
                rc = _run_command([job['run_start']], f, job['scripts_dir'],
                                  timeout_s, holder)
    except HarnessError as e:
        error = str(e)
        rc = 1
    except Exception as e:
        # Anything before the job starts (set_status, _gate) must still be
        # recorded, not propagated past the bookkeeping. The lock is released
        # by the finally either way.
        error = f'{type(e).__name__}: {e}'
        rc = 1
    finally:
        heartbeat.stop()
        gpu = sampler.stop() if sampler else {'gpu_samples': 0}
        load = load_sampler.stop() if load_sampler.started else {}
        _restore_signal_handlers(previous)
        lk.release(owner)
    try:
        return _record_run(solve, run_dir, job, rc, t0, gate, gpu, load, error)
    except Exception as e:
        # The lock is already released; a failure here must not lose the run
        # silently. Record it as failed and re-raise for the runner to log.
        try:
            set_status(run_dir, 'failed',
                       error=f'bookkeeping failed after the job: {e!r}')
        except Exception:
            pass
        raise


def _record_run(solve, run_dir, job, rc, t0, gate, gpu, load, error):
    """Writes summary.json, status.json and the runs.csv row; returns rc."""
    log = run_dir / 'run.log'
    wall = round(time.time() - t0, 1)
    text = log.read_text(errors='replace') if log.exists() else ''
    metrics = components.timer_metrics(timers.parse_reports(text),
                                       solve.icon_component)
    if metrics['timer_total_s'] is None:
        metrics = _metrics_from_other_logs(
            Path(job['exp_root']), solve.icon_component) or metrics
    captured = namelist.capture(job['exp_root'],
                                run_dir / namelist.CAPTURE_DIR)
    checks = logcheck.check_text(text)
    status = 'finished' if rc == 0 and not checks['aborted'] else 'failed'
    summary = {'run_id': job['run_id'], 'exp_id': job['exp_id'],
               'status': status, 'rc': rc, 'wall_s': wall, **metrics, **gpu,
               **checks, **gate, **load,
               'error': error,
               'outputs': find_outputs(Path(job['exp_root'])),
               'output_manifest': integrity.manifest(
                   find_outputs(Path(job['exp_root']))),
               'namelists': captured,
               'components': components.from_namelists(captured),
               'platform': job.get('platform'),
               'coupling_yaml': _capture_coupling_yaml(
                   Path(job['exp_root']), run_dir),
               'simulated_s': job.get('simulated_s'),
               'time_step_s': job.get('time_step_s'),
               'sdpd_total': _sdpd(job.get('simulated_s'),
                                   metrics['timer_total_s']),
               'sdpd_loop': _sdpd(job.get('simulated_s'),
                                  metrics['timer_loop_s']),
               'ended': util.utc_now()}
    util.write_json(run_dir / 'summary.json', summary)
    set_status(run_dir, status, rc=rc, wall_s=wall)
    steps = None
    if job.get('simulated_s') and job.get('time_step_s'):
        steps = int(round(job['simulated_s'] / job['time_step_s']))
    registry.append(solve.registry, {
        'run_id': job['run_id'], 'recorded_utc': util.utc_now(),
        'exp_id': job['exp_id'], 'status': status, 'change': job['change'],
        'previous_run': job['previous_run'], 'git_commit': job['git_commit'],
        'source_dirty': job['source_dirty'], 'sim_start': job['sim_start'],
        'time_step_s': job.get('time_step_s'), 'steps': steps,
        'simulated_s': job.get('simulated_s'),
        'timer_total_s': metrics['timer_total_s'],
        'timer_loop_s': metrics['timer_loop_s'],
        'sdpd_total': summary['sdpd_total'],
        'sdpd_loop': summary['sdpd_loop'],
        'loop_component': metrics['loop_component'],
        'components': ' '.join(summary['components']),
        'machine': (job.get('platform') or {}).get('machine', ''),
        **_legacy_columns(metrics, summary), **gpu,
        'dataset': job.get('dataset', ''),
        'record': os.path.relpath(run_dir, solve.root),
        'notes': job.get('notes', '')})
    return rc


def _capture_coupling_yaml(exp_root, run_dir):
    """Keeps a coupled run's coupling.yaml with the run record (#37 DoD:
    "coupling.yaml kept with the run record"); returns its sha256, or ''.

    The YAC configuration sits in the work directory of the first chunk
    (work/run_<chunk>/) or in work/; it is not a namelist, so it is kept
    beside the captured namelists, not among them.
    """
    found = sorted(exp_root.glob('work/run_*/coupling.yaml')) or sorted(
        exp_root.glob('work/coupling.yaml'))
    if not found:
        return ''
    dest = run_dir / 'coupling.yaml'
    dest.write_bytes(found[0].read_bytes())
    return hashlib.sha256(dest.read_bytes()).hexdigest()


def uses_gpu(job):
    """Whether a run's executable is a GPU build: the build kind its
    experiment was generated against, else its build stamp's."""
    kind = job.get('build_kind') or (job.get('build') or {}).get('kind')
    return kind != 'cpu'


def _gate(solve, job):
    """The machine state at start. Nothing waits for an idle machine; the
    'skipped' gate value keeps old and new records comparable."""
    return {'gate': 'skipped', 'gate_wait_s': 0,
            'load_start': machine.loadavg(),
            'gpu_start_pct': machine.gpu_util() if uses_gpu(job) else None}


def _sdpd(simulated_s, seconds):
    if not simulated_s or not seconds:
        return None
    return round(simulated_s / seconds, 3)


def _legacy_columns(metrics, summary):
    """A runs.csv from before 0.12 has atmosphere-named loop columns; fill
    them only when the loop is the atmosphere's (registry.append drops
    columns the file does not have)."""
    if metrics['loop_component'] != 'atmo':
        return {}
    return {'timer_integrate_nh_s': metrics['timer_loop_s'],
            'sdpd_integrate': summary['sdpd_loop']}


def _metrics_from_other_logs(exp_root, wanted):
    candidates = sorted(exp_root.rglob('*.log'),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates[:10]:
        metrics = components.timer_metrics(
            timers.parse_reports(path.read_text(errors='replace')), wanted)
        if metrics['timer_total_s'] is not None:
            return metrics
    return None


def find_outputs(exp_root):
    """{path relative to exp_root: absolute path} of every model output.

    The comparison pairs files by this relative path, so the reference and
    the run must write the same set; a file the run did not write fails.
    A .nc file inside a .zarr store is part of the store, not an output.
    """
    found = {}
    for pattern in OUTPUT_GLOBS:
        for path in sorted(exp_root.glob(pattern)):
            if any(part.endswith('.zarr') for part in
                   path.relative_to(exp_root).parts[:-1]):
                continue
            found[str(path.relative_to(exp_root))] = str(path)
    if not found:
        # The run template of ICON cfff867f1d runs each chunk in its own
        # work/run_<start>-<end>/ and a config without output_filename =
        # $DATA_DIR/... (the coupled cpl_r2b4_gb10) leaves its output there,
        # next to linked input files. Only files named after the experiment
        # and not links are outputs; keys keep the chunk directory, which is
        # the same for every round of the experiment.
        for path in sorted(exp_root.glob(f'work/run_*/{exp_root.name}_*.nc')):
            if not path.is_symlink():
                found[str(path.relative_to(exp_root))] = str(path)
    return found


# --- detached execution and status ------------------------------------------

def spawn(job_dir):
    """Starts harness.runner on job_dir in its own session.

    Returns (pid, status, started). `started` is True only when the runner
    wrote a status, so a caller can tell "launched" from "runner died before
    it began"; the latter comes back as started=False with whatever status
    the runner left.
    """
    runner_log = job_dir / 'runner.log'
    env = {**os.environ,
           'PYTHONPATH': str(TOOLS_DIR) + (
               ':' + os.environ['PYTHONPATH']
               if os.environ.get('PYTHONPATH') else '')}
    with open(runner_log, 'a') as f:
        proc = subprocess.Popen([sys.executable, '-m', 'harness.runner',
                                 str(job_dir)], cwd=str(TOOLS_DIR), env=env,
                                stdin=subprocess.DEVNULL, stdout=f,
                                stderr=subprocess.STDOUT,
                                start_new_session=True)
    deadline = time.time() + SPAWN_WAIT_S
    while time.time() < deadline:
        status = util.read_json(job_dir / 'status.json', {})
        if status.get('state'):
            return proc.pid, status, True
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    status = util.read_json(job_dir / 'status.json', {})
    return proc.pid, _spawn_failure(status), False


def _spawn_failure(status):
    """The status to report when the runner exited before writing one."""
    if status.get('state'):
        return status
    return {**status, 'state': 'failed',
            'error': 'runner exited before writing a status'}


def jobs(solve):
    """All known jobs with their status, newest first."""
    holder = lock(solve).status()
    found = []
    for base in (solve.runs_dir, solve.builds_dir):
        if not base.is_dir():
            continue
        for job_dir in sorted(base.iterdir(), reverse=True):
            if (job_dir / 'job.json').is_file():
                found.append((job_dir, job_status(job_dir, holder)))
    return found


def status_text(solve, runs=5):
    lines = []
    held = lock(solve).status()
    lines.append(f"lock: held by {held['owner']} (pid {held['pid']}) since "
                 f"{held['since']}" if held else 'lock: free')
    active = [(d, s) for d, s in jobs(solve) if s.get('state') in
              ('running', 'queued', 'stale')]
    for job_dir, status in active:
        lines.append(f"{status['state']}: {job_dir.name} (pid "
                     f"{status.get('pid')}, since {status.get('updated')}, "
                     f"log {status.get('log')})")
    src = solve.icon_source_dir
    if src and (src / 'configure').is_file():
        state = source_state(src)
        lines.append(f"icon: {src} branch {state['branch']} commit "
                     f"{state['git_commit']} dirty={state['source_dirty']}")
    else:
        lines.append(f'icon: source-dir {src or "(not set)"} is not a '
                     'checkout')
    env_dir = solve.icon_env_dir
    if solve.build_root is not None:
        lines.append(f'build environments: {solve.build_root} '
                     f"[{', '.join(solve.env_names()) or 'none'}]; "
                     f'default {solve.icon_env}')
    elif env_dir:
        lines.append(f'build dir: {env_dir}')
    lines.append(f'machine: {solve.icon_machine}')
    for kind in ('gpu', 'cpu') if env_dir else ():
        build = mkexp.find_build(env_dir, kind)
        binary = build / 'bin' / 'icon' if build else None
        stamp = build_stamp(env_dir, kind)
        info = ''
        if stamp:
            mixed = machine.mixed_levels(stamp.get('flags', {}))
            info = (f" (commit {stamp['git_commit']} dirty="
                    f"{stamp['source_dirty']}"
                    + (f'; optimisation differs by language: {mixed}'
                       if mixed else '') + ')')
        lines.append(f'build {kind}: '
                     f"{binary if binary and binary.is_file() else 'none'}"
                     + info)
    last_runs = registry.rows(solve.registry)[-runs:]
    lines.append(f'last runs ({len(last_runs)}):')
    for row in last_runs:
        lines.append(f"  {row.get('run_id')} {row.get('status')} "
                     f"{row.get('exp_id')} sdpd={row.get('sdpd_total') or '-'} "
                     f"gpu_busy={row.get('gpu_busy_frac') or '-'} "
                     f"dirty={row.get('source_dirty')} change={row.get('change')}")
    last_builds = registry.rows(solve.builds_registry)[-runs:]
    if last_builds:
        lines.append(f'last builds ({len(last_builds)}):')
        for row in last_builds:
            lines.append(f"  {row.get('build_id')} {row.get('status')} "
                         f"{row.get('step')} {row.get('duration_s')}s "
                         f"commit={row.get('git_commit')} "
                         f"dirty={row.get('source_dirty')}")
    return '\n'.join(lines)
