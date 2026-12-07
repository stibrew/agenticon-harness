"""Command-line entry points; tools/bin/icon and tools/bin/harness call
main('<group>'), which dispatches on the first argument."""
import argparse
import json
import os
import sys
from pathlib import Path

from harness import HarnessError, artifact, dod, drift, gitutil, icon
from harness import extensions, hooks, issues, instance, labrecord, policy
from harness import pr, security, session
from harness.config import ROOT, Solve
from verification import runcheck


def main(group, argv=None):
    argv = sys.argv[1:] if argv is None else argv
    commands = {**COMMANDS[group], **extensions.commands(ROOT, group)}
    if not argv or argv[0] not in commands:
        asked = bool(argv) and argv[0] in ('-h', '--help')
        print(f"usage: {group} {{{','.join(commands)}}} ...\n"
              f'Each command has --help.',
              file=sys.stdout if asked else sys.stderr)
        sys.exit(0 if asked else 2)
    stop = security.halted(ROOT)
    if stop and not (group == 'harness' and (
            argv[0] == 'hook' or argv[:2] == ['security', 'clear'])):
        print(security.halt_message(stop), file=sys.stderr)
        sys.exit(1)
    try:
        sys.exit(commands[argv[0]](argv[1:]) or 0)
    except security.SecurityStop as e:
        security.halt(ROOT, e.what, e.places)
        try:
            labrecord.add_needs_human(
                ROOT, 'tools/bin/harness security clear',
                f'security stop: {e.what} looked like a secret at '
                f'{e.places}; check it and rotate the secret if it was real')
        except (HarnessError, OSError):
            pass  # the halt file is the record that counts
        print(f'[agenticon] {e}', file=sys.stderr)
        sys.exit(1)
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
    p.add_argument('--env', default='',
                   help='build environment to build into, created if absent '
                        '(default solve.json icon.env): e.g. a capture or '
                        'debug build next to the reference')
    for name, what in (('fcflags', 'Fortran'), ('cflags', 'C'),
                       ('cxxflags', 'C++')):
        p.add_argument(f'--{name}', default='',
                       help=f'{what} flags appended to the configure '
                            "wrapper's (fixed for the environment at its "
                            'first build)')
    p.add_argument('--configure-arg', dest='configure_args', action='append',
                   default=[], help='extra configure argument (repeatable; '
                                    'fixed for the environment at its first '
                                    'build)')
    a = p.parse_args(argv)
    solve = Solve.load()
    drift.guard(solve, 'build')
    env_dir = solve.env_dir(a.env)
    options = {'fcflags': a.fcflags, 'cflags': a.cflags,
               'cxxflags': a.cxxflags, 'configure_args': a.configure_args}
    job_dir, job = icon.prepare_build(solve, a.step, a.jobs, a.unified_mem,
                                      a.gpu_target, a.skip_hiopy,
                                      a.skip_source, env_dir, options)
    if job.get('options'):
        print(f"[agenticon] build options: {job['options']}")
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
    p.add_argument('--build', default='', choices=['gpu', 'cpu'],
                   help="whose SETUP.config to use (default: the machine "
                        "profile's first build kind)")
    p.add_argument('--env', default='',
                   help='build environment to generate against (default '
                        'solve.json icon.env)')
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
                   help='build environment whose scripts to run (default '
                        'solve.json icon.env)')
    a = p.parse_args(argv)
    solve = Solve.load()
    drift.guard(solve, 'run', a.exp_id)
    run_dir, job = icon.prepare_run(solve, a.exp_id, a.change, a.previous,
                                    a.notes, a.pre, a.sample_interval,
                                    icon.env_dir_for(solve, a.env))
    print(f"[agenticon] run {job['run_id']} (exp {a.exp_id}, commit "
          f"{job['git_commit']}, dirty={job['source_dirty']}, previous "
          f"{job['previous_run'] or '-'})")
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
    # A failure that opens a loop gets its fresh-context review at once,
    # when a review command is available; then what is still open or close.
    notes = drift.auto_review(solve) if not result['passed'] else []
    for line in notes + drift.warnings(solve):
        print(line, file=sys.stderr if a.json else sys.stdout)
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


def harness_commit(argv):
    p = _parser('harness commit', 'Path-scoped commit with the solve.json '
                'identity: the harness repo (default), the ICON tree before a '
                'run, or the target repo on its work branch.')
    p.add_argument('-m', '--subject', required=True)
    p.add_argument('-l', '--line', action='append', default=[],
                   help='detail line (at most two)')
    p.add_argument('--repo', default='harness',
                   choices=['harness', 'icon', 'target'])
    p.add_argument('--branch', default='',
                   help='with --repo target: the branch of a solve.json '
                        'github.packets entry (default output.work-branch)')
    p.add_argument('paths', nargs='+')
    a = p.parse_args(argv)
    solve = Solve.load()
    name, email = solve.git_identity
    if a.repo == 'icon':
        # The ICON tree is committed before every run so git_commit in
        # runs.csv names the exact source; that is not a session checkpoint.
        repo = solve.require_icon()
        commit = gitutil.commit(repo, a.subject, a.line, a.paths, name, email,
                                scan_allow=solve.security_scan_allow)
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
        commit = gitutil.commit(repo, a.subject, a.line, a.paths, name, email,
                                scan_allow=solve.security_scan_allow)
        print(f'[agenticon] committed {commit} on {branch} in {repo}')
        return 0
    commit = gitutil.commit(solve.root, a.subject, a.line, a.paths, name,
                            email, scan_allow=solve.security_scan_allow)
    print(f'[agenticon] committed {commit} in {solve.root}')
    touched = security.guardrails_touched(a.paths)
    if touched:
        print(f"[agenticon] guardrail files changed ({', '.join(touched)}): "
              'have the `security-reviewer` agent read this commit')
    return 0


def harness_security(argv):
    p = _parser('harness security', 'The enforced part of the security '
                'review. `scan` looks for secret and injection shapes in '
                'the lines a diff adds; `harness commit` and `harness '
                'issue` run the same scan. A secret there is a security '
                'stop: the session ends and every command refuses until '
                'the human runs `clear`.')
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('clear', help='human only: lift a security stop after '
                   'checking what happened')
    s = sub.add_parser('scan', help='scan the added lines of `git diff '
                       'REVISION` (default HEAD: uncommitted changes to '
                       'tracked files; a new file is scanned when committed)')
    s.add_argument('revision', nargs='?', default='HEAD',
                   help='a commit or range, as git diff takes it')
    s.add_argument('--repo', default='harness',
                   choices=['harness', 'icon', 'target'])
    a = p.parse_args(argv)
    if a.cmd == 'clear':
        stop = security.halted(ROOT)
        if not stop:
            print('[agenticon] no security stop is pending')
            return 0
        print(security.halt_message(stop))
        _require_human('This lifts the security stop', 'clear')
        security.clear(ROOT)
        print('[agenticon] security stop cleared')
        return 0
    allow = ()
    if a.repo == 'harness':
        repo = ROOT  # the template needs no solve.json to be scanned
    else:
        solve = Solve.load()
        allow = solve.security_scan_allow
        repo = (solve.require_icon() if a.repo == 'icon'
                else solve.work_checkout('')[1])
        if not repo or not gitutil.is_repo(repo):
            raise HarnessError('solve.json output.target-repo is not a git '
                               'clone')
    found = gitutil.added_secrets(repo, a.revision, allow)
    for path, line, name in found:
        print(f'{path}:{line}: {name}')
    print(f'[agenticon] {len(found)} secret- or injection-shaped line(s) '
          'added in '
          f'{repo} ({a.revision})')
    return 1 if found else 0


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
                   help='definition of done met; empties workspace/tmp')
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


def harness_drift(argv):
    p = _parser('harness drift', 'Loops the harness detected in the records '
                '(the same course of action failing again and again) and '
                'their fresh-context reviews. While a loop is open, icon '
                'build and the runs of its experiment refuse.')
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('status', help='open loops, held streams, streams close '
                   'to a loop')
    s = sub.add_parser('show', help='write the brief of a loop and print the '
                       'prompt for the dead-end-review subagent')
    s.add_argument('loop', nargs='?', default='',
                   help='loop id (default: the oldest open loop)')
    v = sub.add_parser('review', help='run the review command (solve.json '
                       'drift.review-command) in a separate process and file '
                       'its answer')
    v.add_argument('loop')
    r = sub.add_parser('resolve', help="file the dead-end-review subagent's "
                       'answer from the Claude Code transcript')
    r.add_argument('loop')
    r.add_argument('--review', default='',
                   help='a hand-written review; only with solve.json '
                        'drift.manual-review set by the human')
    a = p.parse_args(argv)
    solve = Solve.load()
    if a.cmd == 'status':
        print(f'[agenticon] {drift.summary(solve)}')
        for line in drift.warnings(solve):
            print(line)
        return 1 if drift.loops(solve) or drift.holds(solve) else 0
    if a.cmd == 'show':
        open_loops = drift.loops(solve)
        if not a.loop and not open_loops:
            print('[agenticon] no open loop')
            return 0
        loop = drift.find(solve, a.loop) if a.loop else open_loops[0]
        target = drift.write_brief(solve, loop)
        print(f'[agenticon] brief written: {target}\n'
              f'[agenticon] to review loop {loop["id"]}:\n  '
              + '\n  '.join(drift.how_to_clear(solve, loop))
              + f'\n[agenticon] the prompt, exactly:\n'
              f'{drift.prompt(solve, loop)}')
        return 0
    if a.cmd == 'review':
        record = drift.review(solve, a.loop)
    elif a.review:
        record = drift.resolve_from_file(solve, a.loop, a.review)
    else:
        record = drift.resolve_from_transcript(solve, a.loop)
    print(f"[agenticon] loop {record['loop']} reviewed: {record['verdict']} "
          f"({record['fresh_context']}); read {record['review']}; "
          '[dead-end] entry appended to lab_record/log.md'
          + ('; the stream stays blocked until the human acknowledges it '
             '(Needs human in STATE.md)' if record['verdict'] ==
             'NEEDS-HUMAN' else ''))
    remaining = drift.loops(solve)
    if remaining:
        print('[agenticon] still open: '
              + ', '.join(l['id'] for l in remaining))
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
    sub.add_parser('sync', help='read the issues of solve.json github into '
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
    p = _parser('harness issue', 'Write to GitHub: comment on an issue of '
                'solve.json github.issues (a ruling request, a proposal, a '
                'result with its ledger ids), or open a new issue in the '
                'same repository for follow-up work. Log the URL in log.md.')
    sub = p.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('comment', help='post a comment on issue N')
    c.add_argument('number', type=int)
    n = sub.add_parser('create', help='open a new issue')
    n.add_argument('--title', required=True)
    for sp in (c, n):
        body = sp.add_mutually_exclusive_group(required=True)
        body.add_argument('--body', help='the text (Markdown)')
        body.add_argument('--body-file', type=Path,
                          help='a file with the text (Markdown)')
    a = p.parse_args(argv)
    text = a.body if a.body is not None else a.body_file.read_text()
    security.refuse(security.scan_text(text), 'issue text')
    if a.cmd == 'create':
        print(f'[agenticon] opened: {issues.create(ROOT, a.title, text)}')
    else:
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
    sub.add_parser('show', help='print the current artifact target and '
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


# Environment variables an agent runtime sets for the commands it runs.
AGENT_ENV = ('HARNESS_RUNTIME', 'CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT',
             'OPENCODE', 'AGENT')


def _require_human(what, word):
    """Commands that replace the harness or delete the record are the
    human's. They refuse inside an agent runtime and without a terminal,
    and they ask for `word` to be typed. The guard denies them as well;
    this holds where there is no hook (opencode)."""
    inside = [name for name in AGENT_ENV if os.environ.get(name)]
    if inside:
        raise HarnessError(
            f'{what}, so it is run by the human from their own terminal, '
            f'not from an agent session ({inside[0]} is set). An agent '
            'records the need under "Needs human" in lab_record/STATE.md.')
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise HarnessError(
            f'{what}, so it needs a terminal to confirm at: run it '
            'yourself, interactively.')
    answer = input(f'[agenticon] {what}. Type "{word}" to continue: ')
    if answer.strip() != word:
        raise HarnessError('not confirmed; nothing was changed')


def harness_upgrade(argv):
    p = _parser('harness upgrade', 'Fetch the boilerplate and merge it into '
                'this instance (never pushes).')
    p.add_argument('--remote', default='upstream')
    p.add_argument('--branch', default='main')
    p.add_argument('--url', default='',
                   help='boilerplate repository, to add the remote once')
    a = p.parse_args(argv)
    _require_human('harness upgrade replaces the template, the guard '
                   'included', 'upgrade')
    result = instance.upgrade(ROOT, a.remote, a.branch, a.url)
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
    if a.force:
        _require_human('harness init --force deletes the lab record',
                       'reset')
    instance.init(ROOT, a.force)
    print('[agenticon] instance initialised; fill solve.json and start a '
          'session')
    return 0


def harness_hook(argv):
    hooks.main()


COMMANDS = {
    'icon': {'build': icon_build, 'experiment': icon_experiment,
             'run': icon_run, 'status': icon_status, 'verify': icon_verify,
             'compare': icon_compare},
    'harness': {'commit': harness_commit, 'session': harness_session,
                'hook': harness_hook,
                'sync': harness_sync, 'security': harness_security,
                'upgrade': harness_upgrade, 'init': harness_init,
                'dod': harness_dod, 'drift': harness_drift, 'artifact': harness_artifact,
                'pr': harness_pr, 'issue': harness_issue}}
