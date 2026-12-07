"""`icon portmap` and `icon quality`, added when solve.json enables `port`."""
import json
import os
import sys
from pathlib import Path

from harness import HarnessError, icon
from harness.cli import _parser
from harness.config import Solve


# The Fortran a port of each component starts from (icon portmap init).
FORTRAN_DIRS = {'atmo': 'src/atm_dyn_iconam', 'ocean': 'src/ocean',
                'land': 'externals/jsbach'}


def icon_quality(argv):
    p = _parser('icon quality', 'Run the software-engineering gate in '
                'solve.json quality (build with warnings as errors, static '
                'analysis, format, tests, sanitizers, coverage floor, port '
                'map) under the machine lock. Recorded in the verify ledger.')
    p.add_argument('--json', action='store_true')
    a = p.parse_args(argv)
    from extensions.port import quality
    solve = Solve.load()
    lk = icon.lock(solve)
    owner = f'quality:{os.getpid()}'
    # Queue behind a running job as icon run and icon build do (0.9.0).
    lk.acquire_wait(owner, float(solve.run_gate.get('lock-wait-s', 7200)),
                    icon.LOCK_POLL_S,
                    lambda held: print(f"[agenticon] {owner}: machine lock held "
                                       f"by {(held or {}).get('owner', '?')}; "
                                       'queued', file=sys.stderr, flush=True))
    heartbeat = icon.Heartbeat(lk)
    heartbeat.start()
    try:
        result = quality.run(solve)
    finally:
        heartbeat.stop()
        lk.release(owner)
    print(json.dumps(result, indent=2, default=str) if a.json
          else quality.format_result(result))
    return 0 if result['passed'] else 1


def icon_portmap(argv):
    p = _parser('icon portmap', 'The Fortran-to-C++ port map: init writes a '
                'skeleton with every procedure in scope; check validates one '
                '(unmapped, missing, stub or still-linked procedures fail).')
    p.add_argument('action', choices=['init', 'check'])
    p.add_argument('path', help='port map JSON (e.g. '
                   'workspace/output/port/portmap.json)')
    p.add_argument('--fortran-dir', action='append', default=[],
                   help='with init: directory under icon.source-dir, '
                        'repeatable (default: the source directory of '
                        'solve.json icon.component)')
    p.add_argument('--executable', default='',
                   help='with check: candidate executable for the link check')
    a = p.parse_args(argv)
    from harness import util
    from extensions.port import portmap
    solve = Solve.load()
    src = solve.require_icon()
    path = Path(a.path)
    if a.action == 'init':
        if path.exists():
            raise HarnessError(f'{path} exists; init writes a new map only')
        dirs = a.fortran_dir
        if not dirs:
            entry = FORTRAN_DIRS.get(solve.icon_component)
            if entry is None:
                raise HarnessError('name the Fortran to port: --fortran-dir '
                                   'DIR, or solve.json icon.component (atmo, '
                                   'ocean, land)')
            dirs = [entry]
        data = portmap.skeleton(src, dirs)
        util.write_json(path, data)
        print(f"[agenticon] {len(data['entries'])} procedures in {path}")
        return 0
    data = util.read_json(path)
    if data is None:
        raise HarnessError(f'{path} missing or not JSON')
    result = portmap.check(data, src, solve.get(
        'port', 'excluded-approved', default=[]) or [],
        a.executable or None)
    c = result['counts']
    print(f"{'PASS' if result['passed'] else 'FAIL'} port map: "
          f"{c['procedures']} procedures, {c['ported']} ported, "
          f"{c['excluded']} excluded, {c['unmapped']} unmapped")
    for line in result['problems'][:30]:
        print(f'  [FAIL] {line}')
    if len(result['problems']) > 30:
        print(f"  ... {len(result['problems']) - 30} more")
    for line in result['warnings'][:10]:
        print(f'  [WARN] {line}')
    return 0 if result['passed'] else 1


# --- harness <command> ---------------------------------------------------


COMMANDS = {'icon': {'quality': icon_quality, 'portmap': icon_portmap}}
