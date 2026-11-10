"""What makes two timings comparable: build flags and the machine's state.

Flags: a build records the optimisation level per language, because the
CPU configurations copied from main ICON build Fortran -O1 and C/C++ -O2; a
Fortran-vs-C++ timing in such a build measures the compiler level as well
(icon-land-port: 3.4x reported, 1.28x at equal -O2, runs
icon-land-port-20261015T133915Z..135217Z).

Machine: the GB10 is shared with users outside this container. /proc/loadavg
and /proc/stat are host-wide, so other users' load is visible there even
though their processes are not.
"""
import os
import re
import threading
import time
from pathlib import Path

from harness import gpu

_OPT = re.compile(r'^(-O\d?|-Ofast|-Os|-fast)$')
_CACHE_LINE = re.compile(r'^([A-Za-z0-9_]+):[A-Z]+=(.*)$')

# The idle gate is off by default (only one container uses this machine; the
# wait after a many-rank run cost minutes per run). The in-run foreign-load
# measurement (max-foreign-cores) stays on either way.
GATE_DEFAULTS = {'enabled': False, 'max-load': 1.5, 'max-gpu-pct': 5,
                 'checks': 3, 'interval-s': 10, 'timeout-s': 1800,
                 'max-foreign-cores': 1.0, 'lock-wait-s': 7200}


# --- build flags -----------------------------------------------------------

def _strip(flags):
    return ' '.join(t for t in flags.split() if not t.startswith(('-I', '-D')))


def build_flags(build_dir):
    """Compile flags of a build directory, by language.

    Fortran and C from icon.mk; C++ from every CMake sub-build
    (CMAKE_CXX_FLAGS, the flags of its CMAKE_BUILD_TYPE and extra
    *_CXX_FLAGS cache entries such as RGK_LAND_CXX_FLAGS).
    """
    build_dir = Path(build_dir)
    flags = {}
    mk = build_dir / 'icon.mk'
    if mk.is_file():
        for line in mk.read_text(errors='replace').splitlines():
            name, _, value = line.partition(':=')
            lang = {'FCFLAGS': 'Fortran', 'CFLAGS': 'C'}.get(name.strip())
            if lang and lang not in flags:
                flags[lang] = _strip(value)
    for cache in sorted(build_dir.glob('**/CMakeCache.txt')):
        if 'CMakeFiles' in cache.parts:
            continue
        entries = {}
        for line in cache.read_text(errors='replace').splitlines():
            m = _CACHE_LINE.match(line)
            if m:
                entries[m.group(1)] = m.group(2).strip().strip("'")
        if 'CMAKE_CXX_FLAGS' not in entries:
            continue
        build_type = entries.get('CMAKE_BUILD_TYPE', '').upper()
        parts = [entries['CMAKE_CXX_FLAGS'],
                 entries.get(f'CMAKE_CXX_FLAGS_{build_type}', '')]
        parts += [v for k, v in sorted(entries.items())
                  if k.endswith('_CXX_FLAGS') and not k.startswith('CMAKE_')]
        rel = cache.parent.relative_to(build_dir)
        if rel.name == 'build':
            rel = rel.parent
        flags[f'C++ {rel}'] = _strip(' '.join(p for p in parts if p))
    return flags


def opt_level(flags):
    """The optimisation option that takes effect (the last one), or ''."""
    found = [t for t in flags.split() if _OPT.match(t)]
    return found[-1] if found else ''


def mixed_levels(flags):
    """Text naming languages built at different optimisation levels, or ''."""
    levels = {}
    for lang, value in flags.items():
        level = opt_level(value)
        if level and lang != 'C':
            levels.setdefault(level, []).append(lang)
    if len(levels) < 2:
        return ''
    return '; '.join(f"{level}: {', '.join(langs)}"
                     for level, langs in sorted(levels.items()))


# Build-record keys of a sub-build that replaces part of ICON's Fortran (the
# C++ ocean of the in-ICON build, ADR-0020 H6). A record without such a key
# built that part in Fortran, so the comparison takes its Fortran flags.
REPLACES_FORTRAN = ('C++ externals/ocean_cpp',)


def _flags_for(record, lang):
    if lang not in record and lang in REPLACES_FORTRAN:
        return record.get('Fortran', '')
    return record.get(lang, '')


def flag_differences(a, b):
    """Optimisation levels that differ between two flag records."""
    out = []
    for lang in sorted(set(a) | set(b)):
        la, lb = opt_level(_flags_for(a, lang)), opt_level(_flags_for(b, lang))
        if la != lb:
            out.append(f"{lang} {la or '-'} vs {lb or '-'}")
    return out


# --- machine state ---------------------------------------------------------

def loadavg():
    return float(Path('/proc/loadavg').read_text().split()[0])


def gpu_util():
    return gpu.query_util()


def wait_idle(cfg, check_gpu=True, read_load=loadavg, read_gpu=gpu_util,
              sleep=time.sleep, clock=time.time):
    """Waits until the machine is idle; returns what the gate saw.

    Idle means 1-minute load below max-load and, if check_gpu, GPU
    utilisation below max-gpu-pct, for `checks` samples in a row. After
    timeout-s the run starts anyway and the record says 'timeout'.
    """
    t0 = clock()
    streak = 0
    while True:
        load = read_load()
        util = read_gpu() if check_gpu else None
        busy = load >= cfg['max-load'] or (
            util is not None and util >= cfg['max-gpu-pct'])
        streak = 0 if busy else streak + 1
        waited = round(clock() - t0)
        if streak >= cfg['checks']:
            return {'gate': 'idle', 'gate_wait_s': waited,
                    'load_start': load, 'gpu_start_pct': util}
        if waited >= cfg['timeout-s']:
            return {'gate': 'timeout', 'gate_wait_s': waited,
                    'load_start': load, 'gpu_start_pct': util}
        sleep(cfg['interval-s'])


def _busy_jiffies():
    fields = Path('/proc/stat').read_text().splitlines()[0].split()[1:]
    user, nice, system, _idle, _iowait, irq, softirq, steal = (
        int(v) for v in fields[:8])
    return user + nice + system + irq + softirq + steal


def _tree_jiffies(root_pid):
    """CPU time of root_pid and its live descendants, reaped children included."""
    procs = {}
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / 'stat').read_text()
        except OSError:
            continue
        rest = stat.rsplit(')', 1)[1].split()
        # rest[1] ppid; rest[11:15] utime, stime, cutime, cstime
        procs[int(entry.name)] = (int(rest[1]),
                                  sum(int(v) for v in rest[11:15]))
    total, todo = 0, [root_pid]
    while todo:
        pid = todo.pop()
        if pid in procs:
            total += procs[pid][1]
        todo += [p for p, (ppid, _) in procs.items() if ppid == pid]
    return total


class LoadSampler:
    """CPU time used by others (host-wide busy time minus this job's tree)."""

    def __init__(self, interval=2.0, root_pid=None):
        self.interval = interval
        self.root_pid = root_pid or os.getpid()
        self.load_max = None
        self.started = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._start = None
        self._t0 = None

    def _now(self):
        return _busy_jiffies(), _tree_jiffies(self.root_pid)

    def start(self):
        self._t0 = time.time()
        self._start = self._now()
        self._thread.start()
        self.started = True

    def _loop(self):
        while not self._stop.is_set():
            load = loadavg()
            self.load_max = max(self.load_max or 0.0, load)
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=self.interval + 10)
        busy, own = self._now()
        elapsed = max(time.time() - self._t0, 1e-6)
        foreign = (busy - self._start[0]) - (own - self._start[1])
        cores = foreign / os.sysconf('SC_CLK_TCK') / elapsed
        return {'foreign_cpu_cores': round(max(cores, 0.0), 2),
                'load_max': self.load_max}


def contention(build_kind, summary, cfg):
    """Reasons why this run's timing may include someone else's load."""
    reasons = []
    gate = summary.get('gate')
    if gate is None:
        return ['no machine-state record (run predates the gate)']
    load = summary.get('load_start')
    # Without the gate the 1-minute load at start mostly is the previous job's
    # (it decays over minutes), so it is no evidence of other load; the
    # in-run foreign-core measurement below is (human ruling 2026-11-09).
    if gate == 'timeout' or (gate != 'skipped' and load is not None
                             and load >= cfg['max-load']):
        reasons.append(f'machine busy at start (gate {gate}, load {load}, '
                       f"GPU {summary.get('gpu_start_pct')}%)")
    cores = summary.get('foreign_cpu_cores')
    if cores is not None and cores > cfg['max-foreign-cores']:
        reasons.append(f'other load used {cores} CPU cores during the run')
    peak = summary.get('gpu_peak_pct')
    if build_kind == 'cpu' and peak is not None and peak >= gpu.BUSY_PCT:
        reasons.append(f'GPU used by another job during a CPU run (peak {peak}%)')
    return reasons
