"""The software-engineering gate for ported code (`icon quality`).

Numbers that match the reference are necessary, not sufficient: a port that
nobody can read, test or change is a liability. The gate runs what the
solve.json `quality` block configures and fails closed:

  "quality": {
    "cwd": "/path/to/port",
    "commands": [
      {"name": "build -Werror", "cmd": "cmake --build build-werror"},
      {"name": "clang-tidy", "cmd": "run-clang-tidy -p build -quiet"},
      {"name": "format", "cmd": "clang-format --dry-run --Werror src/*.cpp"},
      {"name": "unit tests", "cmd": "ctest --test-dir build"},
      {"name": "sanitizers", "cmd": "ctest --test-dir build-asan"}],
    "coverage": {"cmd": "gcovr -r . build", "min-line-pct": 85,
                 "regex": "lines:\\\\s*([0-9.]+)%"},
    "portmap": "workspace/output/port/portmap.json",
    "executable": "/path/to/candidate/bin/icon"}

A command fails on a non-zero exit, a missing tool (127) or a timeout. The
coverage command fails when its output has no percentage the regex can read,
or one below the floor. The port map is checked by verification.portmap.
`required` (default: commands, coverage, portmap) lists the parts that must
be configured; a required part that is missing fails, so an empty block
cannot pass. Every invocation is appended to the ledger (kind 'quality').
"""
import json
import re
import subprocess
from pathlib import Path

from harness import util
from verification import ledger
from extensions.port import portmap

DEFAULT_TIMEOUT_S = 3600
DEFAULT_REQUIRED = ('commands', 'coverage', 'portmap')
DEFAULT_COVERAGE_REGEX = r'lines:\s*([0-9.]+)%'
TAIL_LINES = 40


def _run(cmd, cwd, timeout_s, log):
    """(rc, tail of output); rc 124 on timeout, 127 if the shell fails."""
    # shell=True on purpose: cmd is a command line the human wrote in
    # solve.json `quality` (pipes, `&&`), never text from an issue or a log.
    try:
        proc = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True,
                              text=True, timeout=timeout_s)
        out = (proc.stdout or '') + (proc.stderr or '')
        rc = proc.returncode
    except subprocess.TimeoutExpired as e:
        out = f'{e.stdout or ""}{e.stderr or ""}\ntimeout after {timeout_s}s'
        rc = 124
    except OSError as e:
        out, rc = f'{e!r}', 127
    with open(log, 'a') as f:
        f.write(f'$ {cmd}\n{out}\n[rc {rc}]\n\n')
    return rc, out


def run(solve, record=True):
    """Runs the configured gate; returns {'passed', 'checks', ...}."""
    cfg = solve.get('quality') or {}
    cwd = cfg.get('cwd') or None
    timeout_s = cfg.get('timeout-s', DEFAULT_TIMEOUT_S)
    required = cfg.get('required', list(DEFAULT_REQUIRED))
    stamp = util.stamp()
    out_dir = solve.run_root / 'verify' / 'quality' / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    log = out_dir / 'quality.log'
    checks = []

    def check(name, ok, detail):
        checks.append((name, None if ok is None else bool(ok), detail))

    commands = cfg.get('commands') or []
    if not commands and 'commands' in required:
        check('commands', False, 'solve.json quality.commands is empty')
    for entry in commands:
        rc, out = _run(entry['cmd'], entry.get('cwd', cwd),
                       entry.get('timeout-s', timeout_s), log)
        tail = ' | '.join(out.strip().splitlines()[-3:])[:300]
        check(entry.get('name', entry['cmd']), rc == 0,
              f'rc {rc}' + ('' if rc == 0 else
                            ' (tool missing)' if rc == 127 else '')
              + (f': {tail}' if rc else ''))
    coverage = cfg.get('coverage')
    if coverage:
        rc, out = _run(coverage['cmd'], coverage.get('cwd', cwd),
                       coverage.get('timeout-s', timeout_s), log)
        floor = float(coverage.get('min-line-pct', 0))
        match = re.search(coverage.get('regex', DEFAULT_COVERAGE_REGEX), out)
        if rc != 0:
            check('coverage', False, f'rc {rc}')
        elif not match:
            check('coverage', False, 'no coverage figure in the output')
        else:
            pct = float(match.group(1))
            check('coverage', pct >= floor, f'{pct}% lines (floor {floor}%)')
    elif 'coverage' in required:
        check('coverage', False, 'solve.json quality.coverage is not set')
    map_path = cfg.get('portmap')
    if map_path:
        path = Path(map_path)
        path = path if path.is_absolute() else solve.root / path
        data = util.read_json(path)
        if data is None:
            check('port map', False, f'{path} missing or not JSON')
        else:
            src = solve.icon_source_dir or Path('.')
            result = portmap.check(
                data, src, solve.get('port', 'excluded-approved', default=[])
                or [], cfg.get('executable') or None)
            (out_dir / 'portmap.json').write_text(
                json.dumps(result, indent=2) + '\n')
            counts = result['counts']
            check('port map', result['passed'],
                  f"{counts['procedures']} procedures: {counts['ported']} "
                  f"ported, {counts['excluded']} excluded, "
                  f"{counts['unmapped']} unmapped; "
                  + ('; '.join(result['problems'][:5]) or 'no problems')
                  + (f" (+{len(result['problems']) - 5} more in "
                     f'{out_dir / "portmap.json"})'
                     if len(result['problems']) > 5 else ''))
            if result['warnings']:
                check('port map warnings', None,
                      f"{len(result['warnings'])}: "
                      + '; '.join(result['warnings'][:3]))
    elif 'portmap' in required:
        check('port map', False, 'solve.json quality.portmap is not set')
    if map_path and not cfg.get('executable'):
        check('link check', False, 'solve.json quality.executable is not set: '
              'nothing proves the port does not call the Fortran originals')
    passed = bool(checks) and all(ok is not False for _, ok, _ in checks)
    # Evidence only when every part ran: a gate with parts left out passes
    # but is not canonical.
    missing = [p for p in DEFAULT_REQUIRED if p not in required]
    canonical = not missing
    result = {'passed': passed, 'checks': checks, 'log': str(log),
              'record': str(out_dir)}
    if record:
        result['ledger_id'] = ledger.append(
            solve, 'quality', 'quality', passed, canonical,
            [f'not required: {p}' for p in missing],
            [f'{n}: {d}' for n, ok, d in checks if ok is False],
            {'record': str(out_dir)})
    util.write_json(out_dir / 'result.json', result)
    return result


def format_result(result):
    marks = {True: 'ok', False: 'FAIL', None: 'WARN'}
    lines = [f"{'PASS' if result['passed'] else 'FAIL'} quality gate"]
    for name, ok, detail in result['checks']:
        lines.append(f'  [{marks[ok]}] {name}: {detail}')
    lines.append(f"  log: {result['log']}")
    if 'ledger_id' in result:
        lines.append(f"  ledger: {result['ledger_id']}")
    return '\n'.join(lines)
