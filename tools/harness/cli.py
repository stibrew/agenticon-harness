"""Command-line entry points; tools/bin/icon and tools/bin/harness call
main('<group>'), which dispatches on the first argument."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from harness import HarnessError, artifact, dod, gitutil, guard, icon, labrecord
from harness import hooks, issues, maintenance, policy, pr, session
from harness.config import ROOT, Solve
from verification import runcheck


def main(group, argv=None):
    argv = sys.argv[1:] if argv is None else argv
    commands = COMMANDS[group]
    if not argv or argv[0] not in commands:
        asked = bool(argv) and argv[0] in ('-h', '--help')
        print(f"usage: {group} {{{','.join(commands)}}} ...\n"
              f'Each command has --help.',
              file=sys.stdout if asked else sys.stderr)
        sys.exit(0 if asked else 2)
    try:
        sys.exit(commands[argv[0]](argv[1:]) or 0)
    except HarnessError as e:
        print(f'[agenticon] {e}', file=sys.stderr)
        sys.exit(1)


def _parser(prog, description):
    return argparse.ArgumentParser(prog=prog, description=description)


# --- icon <command> ------------------------------------------------------

def icon_build(argv):
    p = _parser('icon build', 'Build ICON through build-icon.sh under the '
                'machine lock; paths from solve.json.')
    p.add_argument('step', nargs='?', default='all',
                   choices=['all', 'source', 'gpu', 'cpu', 'venv', 'yac',
                            'hiopy'])
    p.add_argument('--jobs', type=int, help='parallel make jobs')
    p.add_argument('--unified-mem', action='store_true')
    p.add_argument('--gpu-target', default='', help='e.g. cc121')
    p.add_argument('--skip-hiopy', action='store_true')
    p.add_argument('--skip-source', action='store_true')
    p.add_argument('--wait', dest='detach', action='store_false',
                   help='block until the build ends; the default is detached')
    p.add_argument('--detach', dest='detach', action='store_true',
                   default=True,
                   help='return at once; poll with icon status (default)')
    p.add_argument('--new', action='store_true',
                   help='build into the next directory of the build series '
                        '(baseline, increment_build1, ...)')
    p.add_argument('--env', default='',
                   help='build into this series member instead of the '
                        'current one')
    p.add_argument('--member', default='',
                   help='build into a named member of the series (created '
                        'if absent; outside the baseline, increment_buildN '
                        'sequence, so never the current one): a capture or '
                        'debug build next to the reference')
    for name, what in (('fcflags', 'Fortran'), ('cflags', 'C'),
                       ('cxxflags', 'C++')):
        p.add_argument(f'--{name}', default='',
                       help=f'{what} flags appended to the configure '
                            "wrapper's (fixed for the member at its first "
                            'build)')
    p.add_argument('--configure-arg', dest='configure_args', action='append',
                   default=[], help='extra configure argument (repeatable; '
                                    'fixed for the member at its first build)')
    a = p.parse_args(argv)
    solve = Solve.load()
    if sum(map(bool, (a.new, a.env, a.member))) > 1:
        raise HarnessError('give one of --new, --env, --member')
    if a.member:
        env_dir = solve.member_env_dir(a.member)
    elif a.new:
        env_dir = solve.next_env_dir()
    else:
        env_dir = icon.env_dir_for(solve, a.env)
    options = {'fcflags': a.fcflags, 'cflags': a.cflags,
               'cxxflags': a.cxxflags, 'configure_args': a.configure_args}
    job_dir, job = icon.prepare_build(solve, a.step, a.jobs, a.unified_mem,
                                      a.gpu_target, a.skip_hiopy,
                                      a.skip_source, env_dir, options)
    if job.get('options'):
        print(f"[agenticon] member options: {job['options']}")
    print(f"[agenticon] build {job['id']}: {' '.join(job['cmd'])}")
    if a.detach:
        pid, status, started = icon.spawn(job_dir)
        print(f"[agenticon] detached (pid {pid}) state={status.get('state')} "
              f"log={job_dir / 'build.log'}")
        if not started:
            print(f"[agenticon] the runner exited early; see "
                  f"{job_dir / 'runner.log'}")
        return 0 if started and status.get('state') in ('running', 'queued') else 1
    rc = icon.execute_build(solve, job_dir)
    print(f"[agenticon] build {job['id']} {'finished' if rc == 0 else 'failed'}"
          f" (rc {rc}); log {job_dir / 'build.log'}")
    return rc


def icon_experiment(argv):
    p = _parser('icon experiment', 'Generate mkexp run scripts for an '
                'experiment config against the current build.')
    p.add_argument('config', nargs='?', help='config name or path; default '
                   'solve.json icon.experiment')
    p.add_argument('overrides', nargs='*', help='KEY=VALUE passed to mkexp')
    p.add_argument('--build', default='gpu', choices=['gpu', 'cpu'],
                   help="whose SETUP.config to use (default gpu)")
    p.add_argument('--env', default='',
                   help='series member to generate against (default: current)')
    a = p.parse_args(argv)
    solve = Solve.load()
    config, overrides = a.config, list(a.overrides)
    if config and '=' in config:
        overrides.insert(0, config)
        config = None
    try:
        exp, scripts = icon.generate_experiment(
            solve, config, overrides, a.build, icon.env_dir_for(solve, a.env))
    except ValueError as e:
        raise HarnessError(str(e))
    print(f'[agenticon] experiment {exp}: scripts in {scripts}')
    return 0


def icon_run(argv):
    p = _parser('icon run', 'Launch an experiment run (detached by default), '
                'sample the GPU, parse timers and register it in runs.csv.')
    p.add_argument('exp_id')
    p.add_argument('--change', required=True,
                   help='what differs from the previous run ("baseline" '
                        'for the first)')
    p.add_argument('--previous', default='',
                   help='run id to compare against (default: last run)')
    p.add_argument('--notes', default='')
    p.add_argument('--pre', action='store_true',
                   help='run the hiopy pre job (--destructive) first')
    p.add_argument('--wait', action='store_true',
                   help='block until the run ends instead of detaching')
    p.add_argument('--sample-interval', type=float, default=2.0)
    p.add_argument('--env', default='',
                   help='series member whose scripts to run (default: current)')
    gate = p.add_mutually_exclusive_group()
    gate.add_argument('--gate', dest='gate', action='store_true', default=None,
                      help='wait for an idle machine before starting (default '
                           'only when solve.json run-gate.enabled is true)')
    gate.add_argument('--no-gate', dest='gate', action='store_false',
                      help='start at once; the run still records other load')
    a = p.parse_args(argv)
    solve = Solve.load()
    run_dir, job = icon.prepare_run(solve, a.exp_id, a.change, a.previous,
                                    a.notes, a.pre, a.sample_interval,
                                    icon.env_dir_for(solve, a.env), a.gate)
    print(f"[agenticon] run {job['run_id']} (exp {a.exp_id}, commit "
          f"{job['git_commit']}, dirty={job['source_dirty']}, previous "
          f"{job['previous_run'] or '-'}, gate "
          f"{'on' if job['gate'] else 'off'})")
    if a.wait:
        rc = icon.execute_run(solve, run_dir)
        if icon.job_status(run_dir).get('state') == 'failed' and \
                not (run_dir / 'run.log').exists():
            # Never started (lock timeout): nothing to verify, and a non-zero
            # exit so a script driving runs does not take it for a result.
            print(f"[agenticon] run {job['run_id']} did not start: "
                  f"{icon.job_status(run_dir).get('error')}")
            return rc or 1
        print(runcheck.format_result(runcheck.verify(solve, job['run_id'])))
        return rc
    pid, status, started = icon.spawn(run_dir)
    print(f"[agenticon] detached (pid {pid}) state={status.get('state')} "
          f"log={run_dir / 'run.log'}; poll with icon status, then "
          f"icon verify {job['run_id']}")
    if not started or status.get('state') not in ('running', 'queued'):
        print(f"[agenticon] runner log: {run_dir / 'runner.log'}")
        return 1
    return 0


def icon_status(argv):
    p = _parser('icon status', 'Lock, running jobs, ICON checkout state, '
                'last runs and builds.')
    p.add_argument('--runs', type=int, default=5)
    a = p.parse_args(argv)
    print(icon.status_text(Solve.load(), a.runs))
    return 0


def icon_verify(argv):
    p = _parser('icon verify', 'Check a registered run: completion, log, '
                'timers, GPU use, outputs against a reference.')
    p.add_argument('run_id')
    p.add_argument('--ref', default='', help='compare against this run')
    p.add_argument('--baseline', action='store_true',
                   help='compare against tests/baseline/<exp_id>.json')
    p.add_argument('--set-baseline', action='store_true',
                   help='store this run as the baseline for its experiment '
                        '(once: an existing baseline is never replaced)')
    p.add_argument('--tolerance-from', default='',
                   help='with --set-baseline: comma-separated perturbed '
                        'reference runs; per-variable tolerances are derived '
                        'from their spread (verification.tolerance)')
    p.add_argument('--factor', type=float, default=None,
                   help='with --tolerance-from: safety factor on the spread '
                        '(default 5)')
    p.add_argument('--rtol', type=float,
                   help='override every tolerance (makes the result '
                        'non-canonical: it is not evidence)')
    p.add_argument('--atol', type=float, help='as --rtol')
    p.add_argument('--min-gpu-busy', type=float,
                   help='override (non-canonical)')
    p.add_argument('--vars', default='',
                   help='comma-separated variables to compare (non-canonical)')
    p.add_argument('--json', action='store_true')
    p.add_argument('--timing', action='store_true',
                   help='force the run to be treated as a speed claim: timing '
                        'warnings (mixed optimisation levels, other load, '
                        'flags differing from the reference) fail it. A '
                        'comparison against --ref or --baseline is already '
                        'treated this way by default')
    p.add_argument('--no-strict-timing', dest='no_strict', action='store_true',
                   help='do not fail the run on timing warnings even when it '
                        'is compared against a reference')
    p.add_argument('--max-slowdown', type=float, default=None,
                   help='percent a run may be slower than the reference before '
                        'it fails (default solve.json verify.max-slowdown-pct, '
                        'else 3)')
    a = p.parse_args(argv)
    solve = Solve.load()
    if a.set_baseline:
        members = [r for r in a.tolerance_from.split(',') if r]
        path = runcheck.set_baseline(solve, a.run_id, a.rtol, a.atol,
                                     a.min_gpu_busy, members, a.factor)
        print(f'[agenticon] baseline written: {path}')
        # The baseline's own tolerances are not an override of this check.
        a.rtol = a.atol = a.min_gpu_busy = None
    variables = [v for v in a.vars.split(',') if v] or None
    strict = False if a.no_strict else (True if a.timing else None)
    result = runcheck.verify(solve, a.run_id, a.ref or None, a.baseline,
                             a.rtol, a.atol, a.min_gpu_busy, variables,
                             a.timing, a.max_slowdown, strict)
    print(json.dumps(result, indent=2, default=str) if a.json
          else runcheck.format_result(result))
    return 0 if result['passed'] else 1


def _files_under(path):
    """{relative path: absolute} of the outputs under a file or directory."""
    from verification import compare
    path = Path(path)
    if path.is_file() or compare.is_store(path):
        return {path.name: str(path)}
    found = {}
    for sub in sorted(path.rglob('*')):
        rel = sub.relative_to(path)
        if any(part.endswith('.zarr') for part in rel.parts[:-1]):
            continue
        if (sub.is_file() and sub.suffix == '.nc') or (
                sub.is_dir() and compare.is_store(sub)):
            found[str(rel)] = str(sub)
    return found


def icon_compare(argv):
    p = _parser('icon compare', 'Compare two output sets (a file, a zarr '
                'store, or a directory of them, paired by relative path): '
                'kernel savepoints of the Fortran reference against the '
                'port, or any two outputs. Recorded in the verify ledger.')
    p.add_argument('reference')
    p.add_argument('candidate')
    p.add_argument('--rtol', type=float, help='non-canonical override')
    p.add_argument('--atol', type=float, help='non-canonical override')
    p.add_argument('--vars', default='', help='non-canonical subset')
    p.add_argument('--json', action='store_true')
    a = p.parse_args(argv)
    from verification import compare, ledger
    solve = Solve.load()
    variables = [v for v in a.vars.split(',') if v] or None
    overrides = [o for o, v in (('rtol', a.rtol), ('atol', a.atol),
                                ('vars', variables)) if v is not None]
    tol = compare.Tolerances(a.rtol, a.atol)
    ref, run = _files_under(a.reference), _files_under(a.candidate)
    result = compare.compare_output_sets(ref, run, tol, variables)
    problems = compare.failures(result)
    record_id = ledger.append(
        solve, 'compare', f'{a.reference} vs {a.candidate}', result['passed'],
        not overrides, overrides, problems,
        {'files': len(ref), 'n_compared': result['n_compared']})
    if a.json:
        print(json.dumps({**result, 'ledger_id': record_id}, indent=2,
                         default=str))
    else:
        top = compare.worst(result)
        print(f"{'PASS' if result['passed'] else 'FAIL'} {len(ref)} file(s), "
              f"{result['n_compared']} variable(s)"
              + (f'; worst {top[0]}/{top[1]} max_abs='
                 f"{top[2]['max_abs']:.3g}" if top else ''))
        for line in problems[:20]:
            print(f'  {line}')
        print(f'  ledger: {record_id}'
              + ('' if not overrides else
                 f" NOT canonical ({', '.join(overrides)})"))
    return 0 if result['passed'] else 1


def icon_quality(argv):
    p = _parser('icon quality', 'Run the software-engineering gate in '
                'solve.json quality (build with warnings as errors, static '
                'analysis, format, tests, sanitizers, coverage floor, port '
                'map) under the machine lock. Recorded in the verify ledger.')
    p.add_argument('--json', action='store_true')
    a = p.parse_args(argv)
    from verification import quality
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
                        'repeatable (default src/ocean)')
    p.add_argument('--executable', default='',
                   help='with check: candidate executable for the link check')
    a = p.parse_args(argv)
    from harness import util
    from verification import portmap
    solve = Solve.load()
    src = solve.require_icon()
    path = Path(a.path)
    if a.action == 'init':
        if path.exists():
            raise HarnessError(f'{path} exists; init writes a new map only')
        data = portmap.skeleton(src, a.fortran_dir or ['src/ocean'])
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

def harness_commit(argv):
    p = _parser('harness commit', 'Checkpoint commit for the harness repo, '
                'or a path-scoped ICON commit. One checkpoint commit per '
                'session; ICON commits are free (pre-run provenance).')
    p.add_argument('-m', '--subject', required=True)
    p.add_argument('-l', '--line', action='append', default=[],
                   help='detail line (at most two)')
    p.add_argument('--repo', default='harness',
                   choices=['harness', 'icon', 'target'])
    p.add_argument('--force', action='store_true',
                   help='allow a second checkpoint commit in one session')
    p.add_argument('--branch', default='',
                   help='with --repo target: a work branch of solve.json '
                        'output.work-branches (default output.work-branch)')
    p.add_argument('paths', nargs='+')
    a = p.parse_args(argv)
    solve = Solve.load()
    name, email = solve.git_identity
    if a.repo == 'icon':
        # The ICON tree is committed before every run so git_commit in
        # runs.csv names the exact source; that is not a session checkpoint.
        repo = solve.require_icon()
        commit = gitutil.commit(repo, a.subject, a.line, a.paths, name, email)
        print(f'[agenticon] committed {commit} in {repo}')
        return 0
    if a.repo == 'target':
        # Code that lives in the issue repository (output.target-repo) is
        # committed on its work branch; `pr prepare` copies the declared code
        # paths from it onto a PR branch built from the base branch.
        branch, repo = solve.work_checkout(a.branch)
        if not repo or not gitutil.is_repo(repo):
            raise HarnessError('solve.json output.target-repo is not a git '
                               'clone; the human provides it')
        if not branch:
            raise HarnessError('solve.json output.work-branch is empty; the '
                               'human names the branch code is committed on')
        current = gitutil.current_branch(repo)
        if current != branch:
            raise HarnessError(f'{repo} is on {current!r}, not the work branch '
                               f'{branch!r}; the harness never switches or '
                               'creates it (the human does)')
        commit = gitutil.commit(repo, a.subject, a.line, a.paths, name, email)
        print(f'[agenticon] committed {commit} on {branch} in {repo}')
        return 0
    # Harness repo: the commit unit is the session checkpoint. Refuse a second
    # one unless asked for, so history is one commit per session, not per
    # arbitrary change.
    session_id = session.current(ROOT).get('id', '')
    if session_id and session.checkpoint_committed(ROOT) and not a.force:
        raise HarnessError(
            'this session already has a checkpoint commit; the commit unit is '
            'the session. Pass --force only to split one deliberately, or '
            'make the change part of the next session.')
    commit = gitutil.commit(solve.root, a.subject, a.line, a.paths, name,
                            email)
    session.mark_checkpoint(ROOT, commit)
    print(f'[agenticon] committed {commit} in {solve.root}')
    return 0


def harness_session(argv):
    p = _parser('harness session', 'Session ritual: start context, end '
                'record, needs-human items, status.')
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('start', help='mark a session start, print context')
    s.add_argument('--id', default='')
    e = sub.add_parser('end', help='record the outcome of this session')
    e.add_argument('--outcome', required=True, help='one line')
    e.add_argument('--comment', default='')
    e.add_argument('--skills-gained', default='',
                   help='path of a skill written this session')
    e.add_argument('--task-complete', action='store_true',
                   help='definition of done met; empties tmp if not persisted')
    e.add_argument('--emit-artifact', action='store_true',
                   help='also write the session artifact (lab record, '
                        'deliverables, provenance) to solve.json '
                        'output.target-repo')
    e.add_argument('--runtime', default='')
    e.add_argument('--tokens-in', default='')
    e.add_argument('--tokens-out', default='')
    n = sub.add_parser('needs-human', help='add a human-only command to '
                       'STATE.md')
    n.add_argument('command')
    n.add_argument('why')
    r = sub.add_parser('reconcile', help='close out a session that stalled '
                       'without the end ritual; reap a stale lock and report '
                       'still-running jobs')
    r.add_argument('--stale-after', type=float,
                   default=session.SESSION_STALE_AFTER_S,
                   help='seconds without a heartbeat before a session counts '
                        'as dead (default %(default)s)')
    sub.add_parser('status', help='current session marker')
    a = p.parse_args(argv)
    if a.cmd == 'start':
        print(session.start(ROOT, a.id))
    elif a.cmd == 'end':
        session_id, row = session.end(ROOT, a.outcome, a.comment,
                                      a.skills_gained, a.task_complete,
                                      a.runtime, a.tokens_in, a.tokens_out)
        print(f'[agenticon] session {session_id} outcome recorded'
              + ('' if row is None else '; stats row appended'))
        checkpoint = session.checkpoint_committed(ROOT)
        if checkpoint:
            print(f'[agenticon] checkpoint commit {checkpoint}')
        else:
            print('[agenticon] no checkpoint commit this session; when the '
                  'work is done, `tools/bin/harness commit -m "<subject>" '
                  '<paths>` makes the one commit for this session')
        if a.emit_artifact:
            try:
                out, info = artifact.emit(Solve.load(ROOT), session_id)
                print(f'[agenticon] artifact written to {info["target"]} '
                      f'({info["files"]} files)')
            except HarnessError as e:
                print(f'[agenticon] artifact not written: {e}', file=sys.stderr)
    elif a.cmd == 'needs-human':
        labrecord.add_needs_human(ROOT, a.command, a.why)
        print('[agenticon] added under "Needs human" in lab_record/STATE.md')
    elif a.cmd == 'reconcile':
        result = session.reconcile(ROOT, a.stale_after)
        print(json.dumps(result, indent=2))
        return 0 if result['interrupted'] or result['running_jobs'] else 1
    else:
        print(json.dumps(session.current(ROOT), indent=2))
    return 0


def harness_dod(argv):
    p = _parser('harness dod', 'The definition of done as a checklist the '
                'task cannot be closed without (drift fix D4).')
    sub = p.add_subparsers(dest='cmd')
    sub.add_parser('show', help='print the checklist and status')
    w = sub.add_parser('init', help='create or refresh lab_record/dod.md '
                       'from solve.json, preserving existing ticks')
    w.add_argument('--force', action='store_true',
                   help='reset every box, discarding ticks')
    sub.add_parser('sync', help='read the GitHub milestone/project named by '
                   'solve.json definition-of-done-source into '
                   'lab_record/dod-source.json and refresh dod.md')
    a = p.parse_args(argv)
    if a.cmd == 'sync':
        found = issues.sync(ROOT)
        if found is None:
            print('[agenticon] solve.json has no definition-of-done-source; '
                  'nothing to sync')
            return 0
        print(f'[agenticon] {len(found)} GitHub issue(s) in the definition '
              'of done')
        done, total, _ = dod.status(ROOT)
        print(f'[agenticon] {done}/{total} ticked')
        return 0
    if a.cmd in (None, 'show'):
        items = dod.parse(ROOT)
        if not items:
            print('[agenticon] lab_record/dod.md is missing; run '
                  '`tools/bin/harness dod init`')
            return 1
        for done, text in items:
            print(f"  [{'x' if done else ' '}] {text}")
        done, total, _ = dod.status(ROOT)
        print(f'[agenticon] {done}/{total} ticked')
        return 0
    path, changed = dod.write(ROOT, force=a.force)
    print(f"[agenticon] {'wrote' if changed else 'kept'} "
          f"{path.relative_to(ROOT)}")
    done, total, _ = dod.status(ROOT)
    print(f'[agenticon] {done}/{total} ticked')
    return 0


def harness_issue(argv):
    p = _parser('harness issue', 'Comment on an issue of solve.json github: '
                'one comment per event (a ruling request, a proposal for the '
                'human, a result with its ledger ids). Log the printed URL in '
                'log.md.')
    sub = p.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('comment', help='post a comment on issue N')
    c.add_argument('number', type=int)
    body = c.add_mutually_exclusive_group(required=True)
    body.add_argument('--body', help='the comment text (Markdown)')
    body.add_argument('--body-file', type=Path,
                      help='a file with the comment text (Markdown)')
    a = p.parse_args(argv)
    text = a.body if a.body is not None else a.body_file.read_text()
    print(f'[agenticon] commented: {issues.comment(ROOT, a.number, text)}')
    return 0


def harness_pr(argv):
    p = _parser('harness pr', 'Finish GitHub issue work through a pull '
                'request: commit the deliverables (report folders, declared '
                'code) on a branch from the base in the issue repo (the '
                'human pushes it), then follow it to merge. The session '
                'artifact stays in workspace/output/artefacts/.')
    sub = p.add_subparsers(dest='cmd', required=True)
    prep = sub.add_parser('prepare', help='check the definition of done, '
                          'commit the deliverables on branch packet-<NAME> '
                          'or issue-<N>-<session>, write the PR body')
    st = sub.add_parser('status', help='ask GitHub whether the PR is merged '
                        'and closed its issues (the task is done only then)')
    for sp in (prep, st):
        which = sp.add_mutually_exclusive_group()
        which.add_argument('--issue', type=int, default=None,
                           help='one issue of solve.json github.issues: only '
                                'its checklist must hold, the PR closes only '
                                'it')
        which.add_argument('--packet', default=None,
                           help='a packet of solve.json github.packets: its '
                                'issues must hold, the PR closes all of them')
    a = p.parse_args(argv)
    if a.cmd == 'prepare':
        info = pr.prepare(ROOT, issue=a.issue, packet=a.packet)
        print(f"[agenticon] committed {info['commit']} on branch "
              f"{info['branch']} in {info['target']}: "
              + ', '.join(info['committed']))
        print(f"[agenticon] PR title: {info['title']}")
        print(f"[agenticon] PR body: {info['body_file']}")
        print(f"[agenticon] session artefacts (local): {info['artefacts']}")
        print(f"[agenticon] the human pushes it: git -C {info['target']} "
              f"push -u origin {info['branch']} (also under Needs human)")
        return 0
    record = pr.status(ROOT, issue=a.issue, packet=a.packet)
    print(f"[agenticon] PR status: {record['status']}"
          + (f" ({record['url']})" if record.get('url') else
             f" (branch {record['branch']} not opened as a PR yet)"))
    return 0 if record['status'] == 'done' else 1


def harness_artifact(argv):
    p = _parser('harness artifact', 'Emit a session\'s lab record, '
                'deliverables and provenance into one persistable directory '
                'next to the implementation repo.')
    sub = p.add_subparsers(dest='cmd', required=True)
    e = sub.add_parser('emit', help='write the artifact for a session')
    e.add_argument('--session', default='',
                   help='session id (default: the current session)')
    e.add_argument('--to', default='',
                   help='target directory (default: solve.json '
                        'output.target-repo, else workspace/output)')
    e.add_argument('--no-runs', action='store_true',
                   help='omit the run and build registries')
    s = sub.add_parser('show', help='print the current artifact target and '
                       'session')
    a = p.parse_args(argv)
    solve = Solve.load()
    if a.cmd == 'show':
        session_id = session.current(ROOT).get('id', '')
        print(f'[agenticon] target: {artifact.artifact_root(solve)}')
        print(f'[agenticon] session: {session_id or "(none)"}')
        return 0
    session_id = a.session or session.current(ROOT).get('id', '')
    out, info = artifact.emit(solve, session_id, dest=a.to or None,
                              include_runs=not a.no_runs)
    print(f'[agenticon] artifact written to {info["target"]} '
          f'({info["files"]} files)')
    print(f'[agenticon] provenance: {out / "provenance.json"}')
    return 0


def harness_guard(argv):
    p = _parser('harness guard', 'sudo/push policy: record a refused '
                'request (three shut the harness down), check a command, '
                'show or reset the state.')
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('strike', help='record a refused request')
    s.add_argument('--what', required=True, choices=['sudo', 'push'])
    s.add_argument('--reason', required=True, help='quote the request')
    s.add_argument('--command', default='',
                   help='the exact command, filed under Needs human')
    c = sub.add_parser('check', help='would this command be denied?')
    c.add_argument('command', nargs=argparse.REMAINDER)
    sub.add_parser('status')
    sub.add_parser('reset', help='human only: clear strikes and shutdown')
    a = p.parse_args(argv)
    if a.cmd == 'strike':
        count, down, text = guard.strike(ROOT, a.what, a.reason,
                                         command=a.command)
        print(text)
        return 3 if down else 0
    if a.cmd == 'check':
        words = a.command[1:] if a.command[:1] == ['--'] else a.command
        reason = guard.check_command(' '.join(words))
        print(reason or 'allowed')
        return 2 if reason else 0
    if a.cmd == 'reset':
        guard.reset(ROOT)
        print('[agenticon] strikes and shutdown flag cleared')
        return 0
    print(json.dumps({'shutdown': guard.is_shutdown(ROOT),
                      'strikes': guard.strike_count(ROOT),
                      'session': guard.current_session_id(ROOT)}, indent=2))
    return 0


def harness_prompt(argv):
    p = _parser('harness prompt', 'Print the agent instructions and the '
                'skill index (or full skills) for API-based agents.')
    p.add_argument('--full', action='store_true', help='include skill bodies')
    p.add_argument('--skill', default='', help='print one skill only')
    a = p.parse_args(argv)
    skills_dir = ROOT / 'skills'
    if a.skill:
        print((skills_dir / a.skill / 'SKILL.md').read_text())
        return 0
    print((ROOT / 'AGENTS.md').read_text())
    print('\n# Skills\n')
    for path in sorted(skills_dir.glob('*/SKILL.md')):
        name, description = _frontmatter(path)
        if a.full:
            print(f'\n---\n\n# skill: {name}\n')
            print(path.read_text())
        else:
            print(f'- {name}: {description}')
    return 0


def _frontmatter(path):
    text = path.read_text()
    name = re.search(r'^name:\s*(.+)$', text, re.M)
    description = re.search(r'^description:\s*(.+)$', text, re.M)
    return (name.group(1).strip() if name else path.parent.name,
            description.group(1).strip() if description else '')


# --- boilerplate loop ------------------------------------------------------

def harness_sync(argv):
    p = _parser('harness sync', 'Render the runtime adapters (.claude, '
                '.opencode, symlinks) from tools/harness/'
                'policy.py.')
    p.add_argument('--check', action='store_true',
                   help='report drift without writing')
    a = p.parse_args(argv)
    if a.check:
        problems = policy.drift(ROOT)
        invalid = policy.validate(ROOT)
        print('\n'.join(f'[agenticon] out of date: {p}' for p in problems))
        print('\n'.join(f'[agenticon] invalid: {p}' for p in invalid))
        if not problems and not invalid:
            print('[agenticon] adapters match the policy and the runtime '
                  'accepts them')
        return 1 if problems or invalid else 0
    changed = policy.sync(ROOT)
    print('\n'.join(f'[agenticon] wrote {c}' for c in changed)
          or '[agenticon] adapters already match the policy')
    invalid = policy.validate(ROOT)
    if invalid:
        print('\n'.join(f'[agenticon] invalid: {p}' for p in invalid))
        return 1
    return 0


def harness_feedback(argv):
    p = _parser('harness feedback', 'Feedback about the harness itself, '
                'written in an instance for the boilerplate to harvest.')
    sub = p.add_subparsers(dest='cmd', required=True)
    add = sub.add_parser('add')
    add.add_argument('--target', required=True,
                     help='what to change: skills/<name>, AGENTS.md, '
                          'tools/..., policy')
    add.add_argument('--kind', required=True, choices=maintenance.KINDS)
    add.add_argument('--title', required=True)
    add.add_argument('--body', default='', help='what and why, with numbers')
    add.add_argument('--evidence', default='', help='run and session ids')
    sub.add_parser('list')
    a = p.parse_args(argv)
    if a.cmd == 'add':
        path = maintenance.feedback_add(ROOT, a.target, a.kind, a.title,
                                        a.body, a.evidence)
        print(f'[agenticon] wrote {path.relative_to(ROOT)}')
        return 0
    for path in maintenance.feedback_list(ROOT):
        meta, _ = maintenance.parse_frontmatter(path.read_text())
        print(f"{path.name}: {meta.get('target', '?')} ({meta.get('kind')})")
    return 0


def harness_harvest(argv):
    p = _parser('harness harvest', 'Collect harness feedback, changed and '
                'new skills and hook errors from instances into plan.md '
                'tasks of this boilerplate.')
    p.add_argument('sources', nargs='+',
                   help='instance checkout paths or git URLs')
    a = p.parse_args(argv)
    items, record = maintenance.harvest(ROOT, a.sources)
    if not items:
        print('[agenticon] nothing to harvest')
        return 0
    for item in items:
        print(f"[agenticon] {item['target']}: {item['title']} "
              f"({item['kind']}, from {item['source']})")
    print(f'[agenticon] {len(items)} task(s) appended to lab_record/plan.md; '
          f'record in {record.relative_to(ROOT)}')
    return 0


def harness_upgrade(argv):
    p = _parser('harness upgrade', 'Fetch the boilerplate and merge it into '
                'this instance (never pushes).')
    p.add_argument('--remote', default='upstream')
    p.add_argument('--branch', default='main')
    p.add_argument('--url', default='',
                   help='boilerplate repository, to add the remote once')
    a = p.parse_args(argv)
    result = maintenance.upgrade(ROOT, a.remote, a.branch, a.url)
    if not result['updated']:
        print(f"[agenticon] up to date (version {result['version'] or '?'})")
        return 0
    print(f"[agenticon] upgraded {result['before'] or '?'} -> "
          f"{result['version'] or '?'}:\n{result['pending']}")
    return 0


def harness_init(argv):
    p = _parser('harness init', 'Turn a clone of the boilerplate into a '
                'fresh instance: template lab record, empty registries, '
                'blank task fields in solve.json.')
    p.add_argument('--force', action='store_true',
                   help='reset even though runs or sessions are recorded')
    a = p.parse_args(argv)
    maintenance.init(ROOT, a.force)
    print('[agenticon] instance initialised; fill solve.json and start a '
          'session')
    return 0


def harness_hook(argv):
    hooks.main()


COMMANDS = {
    'icon': {'build': icon_build, 'experiment': icon_experiment,
             'run': icon_run, 'status': icon_status, 'verify': icon_verify,
             'compare': icon_compare, 'quality': icon_quality,
             'portmap': icon_portmap},
    'harness': {'commit': harness_commit, 'session': harness_session,
                'guard': harness_guard, 'prompt': harness_prompt,
                'feedback': harness_feedback, 'hook': harness_hook,
                'sync': harness_sync, 'harvest': harness_harvest,
                'upgrade': harness_upgrade, 'init': harness_init,
                'dod': harness_dod, 'artifact': harness_artifact,
                'pr': harness_pr, 'issue': harness_issue}}
