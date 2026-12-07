"""The checks icon verify applies to a registered run.

Verification is the gate a port must pass, so it is written to fail closed:
a check that cannot be made (missing output, missing namelists, no physics
spec, an unproven reference) fails or warns, it never passes by absence. Each
invocation is appended to the ledger (verification.ledger) with the options
that loosened it; only a canonical pass is evidence.
"""
import shutil
from pathlib import Path

from harness import HarnessError, machine, registry, timers, util
from verification import (compare, integrity, ledger, logcheck, namelist,
                          physics, tolerance)

DEFAULT_MIN_GPU_BUSY = 0.5
# A run compared against a reference may be this much slower before it fails.
# The task is to find the fastest configuration, so a result that is slower
# than the reference beyond noise must not pass: without this, "it passed"
# becomes the bar and quality drifts down over a long task. Percent.
DEFAULT_MAX_SLOWDOWN_PCT = 3.0
# solve.json verify block overrides, see Solve.verify:
#   max-slowdown-pct   float, the D2 threshold
#   reference-env      build environment the reference (Fortran) runs come
#                      from; a baseline from another one is refused
#   namelist-allow     fnmatch patterns of namelist keys that may differ
#   physics            a preset, rules, or {EXP_ID pattern: either}
#                      (verification.physics); unset: the run's components'
#   manual-tolerance-ok  true when the human accepts hand-set baseline
#                      tolerances; otherwise they fail the tolerance check
#   dod-evidence       "required": every ticked DoD item cites a ledger id
VERIFY_DEFAULTS = {'max-slowdown-pct': DEFAULT_MAX_SLOWDOWN_PCT,
                   'reference-env': '', 'namelist-allow': [], 'physics': [],
                   'manual-tolerance-ok': False, 'dod-evidence': 'optional'}
TOLERANCE_SOURCES = ('default', 'ensemble', 'manual')
# Checks whose warning ("could not be made") makes a pass non-canonical.
PARITY_CHECKS = ('reference provenance', 'reference intact', 'namelists vs',
                 'physics', 'run outputs intact')
# --factor above this would let an ensemble excuse anything.
MAX_FACTOR = tolerance.DEFAULT_FACTOR


def baseline_path(solve, exp_id):
    return solve.root / 'tests' / 'baseline' / f'{exp_id}.json'


def baseline_namelists(solve, exp_id):
    return solve.root / 'tests' / 'baseline' / f'{exp_id}.namelists'


def load_run(solve, run_id):
    run_dir = solve.runs_dir / run_id
    summary = util.read_json(run_dir / 'summary.json')
    job = util.read_json(run_dir / 'job.json')
    if not job:
        raise HarnessError(f'unknown run {run_id}: no {run_dir}/job.json')
    if not summary:
        status = util.read_json(run_dir / 'status.json', {})
        raise HarnessError(f'run {run_id} has no summary yet (state '
                           f"{status.get('state', 'unknown')})")
    return run_dir, job, summary


def run_row(solve, run_id):
    return registry.find_row(solve.registry, 'run_id', run_id) or {}


def output_set(summary):
    """{relative path: absolute path} of a run's outputs."""
    return dict(summary.get('outputs') or {})


def env_name(job):
    env = job.get('env_dir') or ''
    return Path(env).name if env else ''


def overrides_of(solve, rtol=None, atol=None, min_gpu_busy=None,
                 variables=None, max_slowdown_pct=None, strict_timing=None):
    """The options of this invocation that loosen or narrow a check."""
    out = []
    if rtol is not None:
        out.append(f'rtol={rtol}')
    if atol is not None:
        out.append(f'atol={atol}')
    if min_gpu_busy is not None:
        out.append(f'min_gpu_busy={min_gpu_busy}')
    if variables:
        out.append('vars=' + ','.join(variables))
    default_slow = solve.verify.get('max-slowdown-pct',
                                    DEFAULT_MAX_SLOWDOWN_PCT)
    if max_slowdown_pct is not None and max_slowdown_pct != default_slow:
        out.append(f'max_slowdown_pct={max_slowdown_pct}')
    if strict_timing is False:
        out.append('no-strict-timing')
    return out


def verify(solve, run_id, ref=None, baseline=False, rtol=None, atol=None,
           min_gpu_busy=None, variables=None, timing=False,
           max_slowdown_pct=None, strict_timing=None, record=True):
    """Returns {'passed': bool, 'checks': [(name, ok, detail)], ...}.

    ok is None for a warning, which does not fail the run. A comparison
    against a reference or baseline is a performance claim: a slowdown beyond
    max_slowdown_pct fails it (D2), and timing warnings (mixed optimisation
    levels, other load) fail it unless strict_timing is False (D3). Without a
    reference there is nothing to compare, so timing stays a warning.

    With record=True the invocation is appended to the ledger and the result
    carries its id ('ledger_id') and whether it is 'canonical' evidence.
    """
    overrides = overrides_of(solve, rtol, atol, min_gpu_busy, variables,
                             max_slowdown_pct, strict_timing)
    run_dir, job, summary = load_run(solve, run_id)
    base = util.read_json(baseline_path(solve, job['exp_id'])) if baseline \
        else None
    if baseline and not base:
        raise HarnessError(f'no baseline for {job["exp_id"]}; set one with '
                           'icon verify <run> --set-baseline')
    if rtol is not None or atol is not None:
        tol = compare.Tolerances(rtol, atol)
    elif base:
        tol = _baseline_tolerances(base)
    else:
        tol = compare.Tolerances()
    min_busy = min_gpu_busy if min_gpu_busy is not None else (
        base or {}).get('min_gpu_busy', DEFAULT_MIN_GPU_BUSY)
    if max_slowdown_pct is None:
        max_slowdown_pct = solve.verify.get('max-slowdown-pct',
                                            DEFAULT_MAX_SLOWDOWN_PCT)
    # A speed claim is any run checked against a reference; timing is fatal
    # there by default (D3) and a warning otherwise.
    compared = bool(ref or baseline)
    if strict_timing is None:
        strict = compared or bool(timing)
    else:
        strict = strict_timing
    checks = []

    def check(name, ok, detail):
        checks.append((name, None if ok is None else bool(ok), detail))

    check('finished', summary.get('status') == 'finished',
          f"status={summary.get('status')} rc={summary.get('rc')}")
    check('completion marker', summary.get('finished_marker'),
          'found' if summary.get('finished_marker') else 'not in run.log')
    check('no abort', not summary.get('aborted'),
          '; '.join(summary.get('abort_lines') or []) or 'none')
    # Re-read the log: summaries recorded before a logcheck fix keep stale
    # samples (the IC reader's missing-value prints counted as NaN).
    log = run_dir / 'run.log'
    nan_lines = (logcheck.check_text(log.read_text(errors='replace'))
                 ['nan_lines'] if log.is_file() else summary.get('nan_lines'))
    check('no NaN', not nan_lines, '; '.join(nan_lines or []) or 'none')
    _timer_check(check, summary, run_dir)
    build = job.get('build') or {}
    check('source clean', job.get('source_dirty') == 'no',
          f"commit {job.get('git_commit')} dirty={job.get('source_dirty')}"
          + (f" (executable of {build.get('build_id')})" if build else
             ' (from the checkout at run time; no build stamp)'))
    busy = summary.get('gpu_busy_frac')
    if (job.get('build_kind') or build.get('kind')) == 'cpu':
        check('gpu busy', None, 'CPU build: not applicable')
    else:
        check('gpu busy', busy is not None and busy >= min_busy,
              f'gpu_busy_frac={busy} (min {min_busy}, peak '
              f"{summary.get('gpu_peak_pct')}%, {summary.get('gpu_samples')} "
              'samples)')
    result = {'run_id': run_id, 'exp_id': job['exp_id'], 'checks': checks,
              'sdpd_total': summary.get('sdpd_total'),
              'sdpd_loop': loop_value(summary, 'sdpd'),
              'max_slowdown_pct': max_slowdown_pct,
              'overrides': overrides}
    ref_files, ref_label, ref_namelists, ref_replace = None, '', None, ()
    reasons = timing_reasons(solve, job, summary)
    if base:
        ref_label = f"baseline {base.get('run_id')}"
        ref_files = output_set(base)
        ref_namelists = baseline_namelists(solve, job['exp_id'])
        ref_replace = _replacements(base)
        _reference_checks(solve, check, run_id, job, base, ref_files)
        check('same machine', *machine.same_platform(
            _platform(job, summary), base.get('platform')))
        _sdpd_check(check, summary, base.get('metrics', {}), ref_label,
                    max_slowdown_pct)
        reasons += timing_reasons(solve, job, summary, base, base.get(
            'machine', {}), ref_label)
    if ref:
        ref_dir, ref_job, ref_summary = load_run(solve, ref)
        ref_files, ref_label = output_set(ref_summary), f'run {ref}'
        ref_namelists = ref_dir / namelist.CAPTURE_DIR
        ref_replace = _replacements(ref_job)
        if ref == run_id:
            check('distinct reference', False, 'a run compared with itself '
                  'proves nothing')
        check('same machine', *machine.same_platform(
            _platform(job, summary), _platform(ref_job, ref_summary)))
        wanted = solve.verify.get('reference-env') or ''
        have = env_name(ref_job)
        check('reference provenance', True if wanted and have == wanted
              else None, f'reference run from build {have or "unknown"}; '
              f'verify.reference-env is {wanted or "unset"}'
              + ('' if wanted and have == wanted else
                 ' (a comparison between two non-reference builds is not '
                 'evidence of fidelity)'))
        if ref_job['exp_id'] != job['exp_id']:
            check('same experiment', False,
                  f"{ref_job['exp_id']} vs {job['exp_id']}")
        _sdpd_check(check, summary, ref_summary, ref_label, max_slowdown_pct)
        reasons += timing_reasons(solve, job, summary, ref_job, ref_summary,
                                  ref_label)
    check('timing comparable', (False if strict else None) if reasons else True,
          '; '.join(reasons) or _levels_text(build.get('flags', {})))
    run_files = output_set(summary)
    if summary.get('output_manifest'):
        problems = integrity.check(run_files, summary['output_manifest'])
        check('run outputs intact', not problems, '; '.join(problems[:5]) or
              f"{len(summary['output_manifest'])} file(s) match their "
              'sha256 at registration')
    elif compared:
        check('run outputs intact', None, 'run registered without an output '
              'manifest (before 0.2); its outputs are unverified')
    if compared:
        _namelist_check(solve, check, ref_namelists, ref_replace,
                        run_dir / namelist.CAPTURE_DIR, _replacements(job),
                        ref_label)
        _output_check(check, result, ref_files, run_files, ref_label, tol,
                      variables)
    _physics_check(solve, check, job.get('exp_id', ''), run_files,
                   ref_files if compared else None,
                   summary.get('components') or ())
    result['passed'] = all(ok is not False for _, ok, _ in checks)
    # A check that could not be made is not evidence: a pass with a warning
    # on any parity check is recorded, but not canonical.
    unproven = [n for n, ok, _ in checks if ok is None and n.startswith(
        PARITY_CHECKS)]
    result['unproven'] = unproven
    result['canonical'] = compared and not overrides and not unproven
    if record:
        failures = [f'{n}: {d}' for n, ok, d in checks if ok is False]
        result['ledger_id'] = ledger.append(
            solve, 'run', run_id, result['passed'], result['canonical'],
            overrides + [f'unproven: {n}' for n in unproven], failures,
            {'ref': ref or '', 'baseline': (base or {}).get('run_id', ''),
             'exp_id': job['exp_id'], 'env': env_name(job),
             'warnings': [n for n, ok, _ in checks if ok is None]})
    return result


def _replacements(record):
    """Run-specific directories to neutralise before a namelist diff."""
    return tuple((v, f'<{k.upper()}>') for k, v in (
        ('exp_root', record.get('exp_root', '')),
        ('env_dir', record.get('env_dir', ''))) if v)


def _baseline_tolerances(base):
    if base.get('tolerances'):
        return compare.Tolerances.from_dict(base['tolerances'])
    return compare.Tolerances(base.get('rtol'), base.get('atol'))


def _reference_checks(solve, check, run_id, job, base, ref_files):
    """Where the baseline came from, and whether it is still what it was."""
    if base.get('run_id') == run_id:
        check('distinct reference', False, 'the baseline run compared with '
              'itself proves nothing')
    wanted = solve.verify.get('reference-env') or ''
    have = base.get('env', '')
    if wanted:
        check('reference provenance', have == wanted,
              f'baseline from build {have or "unknown"}; solve.json '
              f'verify.reference-env is {wanted}')
    else:
        check('reference provenance', None,
              f'baseline from build {have or "unknown"}; set solve.json '
              'verify.reference-env so that only the reference '
              'implementation can be a baseline')
    source = base.get('tolerance_source', 'manual' if base.get('rtol') not in (
        None, compare.DEFAULT_RTOL) else 'default')
    if source == 'manual' and not solve.verify.get('manual-tolerance-ok'):
        check('tolerance provenance', False,
              'baseline tolerances were set by hand; derive them with '
              '--tolerance-from, or the human sets verify.manual-tolerance-ok')
    else:
        check('tolerance provenance', True, source + (
            f" ({', '.join(base.get('ensemble', []))})"
            if base.get('ensemble') else ''))
    manifest = base.get('manifest')
    if manifest:
        problems = integrity.check(ref_files, manifest)
        check('reference intact', not problems,
              '; '.join(problems[:5]) or f'{len(manifest)} file(s) match '
              'their sha256 at baseline time')
    else:
        check('reference intact', None, 'baseline has no manifest (set '
              'before 0.2); the reference output is unverified')
# Keys a decomposition ensemble varies on purpose (the human's TC2 ruling
# of 2026-11-09: members differ in the number of ocean ranks). Allowed
# between ensemble members only; a run checked against the baseline must
# still match every key.
ENSEMBLE_DECOMPOSITION_KEYS = (
    '*master_model_nml.model_max_rank',
    '*master_model_nml.model_rank_group_size',
)


def timing_reasons(solve, job, summary, ref_job=None, ref_summary=None,
                   label=''):
    """Why a timing of this run (against ref_job) may not mean what it says.

    Without ref_job: about the run alone (its build mixes optimisation
    levels, other load during the run). With ref_job: what differs from it.
    """
    cfg = solve.run_gate
    flags = (job.get('build') or {}).get('flags')
    if ref_job is None:
        reasons = []
        if not flags:
            reasons.append('build flags of the executable not recorded')
        elif machine.mixed_levels(flags):
            reasons.append('languages built at different optimisation levels '
                           f'({machine.mixed_levels(flags)}): a timing of one '
                           'language against another includes the compiler '
                           'level')
        kind = (job.get('build') or {}).get('kind')
        reasons += [f'this run: {r}' for r in
                    machine.contention(kind, summary, cfg)]
        return reasons
    ref_build = ref_job.get('build') or {}
    if not ref_build.get('flags'):
        return [f'{label}: build flags not recorded']
    reasons = []
    if flags:
        diff = machine.flag_differences(flags, ref_build['flags'],
                                        solve.replaces_fortran)
        if diff:
            reasons.append(f'optimisation differs from {label}: '
                           + ', '.join(diff))
    reasons += [f'{label}: {r}' for r in
                machine.contention(ref_build.get('kind'), ref_summary or {},
                                   cfg)]
    return reasons


def _levels_text(flags):
    levels = sorted({f'{lang} {machine.opt_level(v)}' for lang, v in
                     flags.items() if machine.opt_level(v)})
    return 'flags ' + (', '.join(levels) if levels else 'not recorded') + \
        '; machine idle'


def _platform(job, summary):
    return summary.get('platform') or job.get('platform')


def loop_component(record):
    """The component whose loop timer a summary or baseline metrics hold;
    records before 0.12 timed the atmosphere's integrate_nh."""
    if 'loop_component' in record:
        return record['loop_component']
    return 'atmo' if record.get('sdpd_integrate') is not None else ''


def loop_value(record, kind):
    """sdpd_loop or timer_loop_s, read from a pre-0.12 record too."""
    if kind == 'sdpd':
        value = record.get('sdpd_loop')
        return value if value is not None else record.get('sdpd_integrate')
    value = record.get('timer_loop_s')
    return value if value is not None else record.get('timer_integrate_nh_s')


def _sdpd_check(check, summary, ref_metrics, label, max_slowdown_pct):
    """Fails a run that is slower than the reference beyond the threshold.

    Only slowdown fails: getting faster is the goal. A missing reference
    metric is a warning, not a failure, so a baseline without timings does
    not block verification for another reason. Loop rates compare only
    when both time the same component's loop.
    """
    same_loop = loop_component(summary) == loop_component(ref_metrics)
    for key in ('sdpd_total', 'sdpd_loop'):
        if key == 'sdpd_total':
            a, b = summary.get(key), ref_metrics.get(key)
        elif same_loop:
            a, b = loop_value(summary, 'sdpd'), loop_value(ref_metrics, 'sdpd')
        else:
            check(f'{key} vs {label}', None, 'loops of different components '
                  f'({loop_component(summary) or "?"} vs '
                  f'{loop_component(ref_metrics) or "?"})')
            continue
        if not a or not b:
            check(f'{key} vs {label}', None, f'{a} vs {b} (not comparable)')
            continue
        change = (a - b) / b * 100
        ok = None if max_slowdown_pct is None else change >= -max_slowdown_pct
        check(f'{key} vs {label}', ok,
              f'{a} vs {b} ({change:+.1f}%; limit -{max_slowdown_pct}%)')


def _namelist_check(solve, check, ref_dir, ref_replace, run_dir,
                    run_replace, label):
    ref = namelist.load(ref_dir, ref_replace) if ref_dir else {}
    run = namelist.load(run_dir, run_replace)
    name = f'namelists vs {label}'
    if not ref:
        check(name, None, 'reference has no captured namelists; '
              'configuration parity is unproven')
        return
    if not run:
        check(name, False, 'run has no captured namelists, the reference '
              f'has {len({k.split(":")[0] for k in ref})} file(s)')
        return
    allow = solve.verify.get('namelist-allow') or []
    differences, allowed = namelist.diff(ref, run, allow)
    detail = (f'{len(ref)} keys; '
              + (f'{len(differences)} differ: ' + '; '.join(
                  f'{k} {a!r} -> {b!r}' for k, a, b in differences[:5])
                 if differences else 'identical')
              + (f'; {len(allowed)} allowed difference(s)' if allowed
                 else ''))
    check(name, not differences, detail)


def _timer_check(check, summary, run_dir):
    """A timer report must be in the log; 'total' is needed only for SDPD.

    The ocean testbed (run_nml test_mode) prints its timers but has no time
    loop and so no 'total' timer: the report proves the run reached the end,
    and the SDPD comparisons then warn as not comparable.
    """
    total = summary.get('timer_total_s')
    if total is not None:
        check('timer report', True, f"total={total} "
              f"loop ({loop_component(summary) or '-'})="
              f"{loop_value(summary, 'timer')}")
        return
    log = Path(run_dir) / 'run.log'
    reports = timers.parse_reports(log.read_text(errors='replace')) \
        if log.is_file() else []
    check('timer report', bool(reports),
          f"{len(reports)} report(s) without a 'total' timer (no time loop); "
          'SDPD not computed' if reports else 'no timer report in run.log')


def _physics_check(solve, check, exp_id, run_files, ref_files,
                   components=()):
    configured = solve.verify.get('physics')
    try:
        spec = (physics.spec_from(configured, exp_id) if configured
                else physics.default_spec(components))
    except ValueError as e:
        check('physics', False, str(e))
        return
    if not spec:
        check('physics', None, f'no physics invariants for {exp_id} '
              f"(components {', '.join(components) or 'unknown'}; set "
              'solve.json verify.physics)')
        return
    if not run_files:
        check('physics', False, 'run has no output files')
        return
    try:
        results = physics.check(run_files, spec, ref_files)
    except Exception as e:  # unreadable output: a failure, not a crash
        check('physics', False, f'physics check failed: {e!r}')
        return
    if not results:
        check('physics', False, 'every rule was optional and none applied')
    for name, ok, detail in results:
        check(name, ok, detail)


def _output_check(check, result, ref_files, run_files, label, tol,
                  variables):
    name = f'output vs {label}'
    if not run_files:
        check(name, False, 'run has no output files')
        return
    if not ref_files:
        check(name, False, 'reference has no output files')
        return
    same = [k for k in ref_files if k in run_files and
            Path(ref_files[k]).resolve() == Path(run_files[k]).resolve()]
    if same:
        check(name, False, 'run and reference outputs are the same files: '
              + ', '.join(same[:3]))
        return
    try:
        comparison = compare.compare_output_sets(ref_files, run_files, tol,
                                                 variables)
    except Exception as e:  # any reader failure is a failed check, not a crash
        check(name, False, f'comparison failed: {e!r}')
        return
    result['comparison'] = comparison
    top = compare.worst(comparison)
    loose = tol.loosest()
    reasons = compare.failures(comparison)
    detail = (f'{len(ref_files)} file(s), {comparison["n_compared"]} '
              f'variable(s); tolerance default rtol={tol.rtol} atol={tol.atol}'
              f', {len(tol.variables)} per-variable (loosest rtol={loose[0]} '
              f'atol={loose[1]}); '
              + (f'worst {top[0]}/{top[1]} max_abs={top[2].get("max_abs"):.3g}'
                 f' max_rel={top[2].get("max_rel"):.3g}'
                 if top else 'no numeric variables')
              + (f'; {len(reasons)} problem(s): ' + '; '.join(reasons[:5])
                 if reasons else '')
              + (f"; extra in run: {', '.join(comparison['extra_files'][:3])}"
                 if comparison['extra_files'] else ''))
    check(name, comparison['passed'], detail)


def set_baseline(solve, run_id, rtol=None, atol=None, min_gpu_busy=None,
                 tolerance_from=None, factor=None):
    """Stores run_id as the known-good reference for its experiment.

    Refuses to replace an existing baseline (that is a human action: delete
    the file), a run that did not finish, a run from a dirty tree, a run
    without outputs, and, when solve.json verify.reference-env is set, a run
    from any other build. Tolerances come from an ensemble of reference runs
    (tolerance_from, see verification.tolerance), else from rtol/atol
    (recorded as 'manual'), else the defaults.
    """
    path = baseline_path(solve, '')
    run_dir, job, summary = load_run(solve, run_id)
    path = baseline_path(solve, job['exp_id'])
    if path.exists():
        raise HarnessError(
            f'{path} exists (baseline {util.read_json(path, {}).get("run_id")}'
            '). A baseline is set once; replacing it is a human action: the '
            'human deletes the file (and its .namelists directory) and says '
            'why in log.md. File it under ## Needs human.')
    if summary.get('status') != 'finished':
        raise HarnessError(f'{run_id} did not finish; not a baseline')
    contended = machine.contention((job.get('build') or {}).get('kind'),
                                   summary, solve.run_gate)
    if contended:
        # Its timing becomes the reference of every later --baseline check:
        # a contended baseline makes all of them fail (2026-11-10: nine
        # baselines set from rounds with 3-5 foreign cores).
        raise HarnessError(f'{run_id} ran on a busy machine ('
                           + '; '.join(contended) + '); a baseline needs a '
                           'quiet run (icon run --gate, nothing else running)')
    if job.get('source_dirty') != 'no':
        raise HarnessError(f'{run_id} was built from a dirty tree '
                           f"(dirty={job.get('source_dirty')}); a baseline "
                           'must be reproducible from a commit')
    wanted = solve.verify.get('reference-env') or ''
    if wanted and env_name(job) != wanted:
        raise HarnessError(f'{run_id} ran from build {env_name(job)!r}; '
                           f'verify.reference-env is {wanted!r}: only the '
                           'reference implementation can be a baseline')
    outputs = output_set(summary)
    if not outputs:
        raise HarnessError(f'{run_id} has no output files; a baseline '
                           'without outputs cannot check anything')
    ensemble = list(tolerance_from or [])
    report = {}
    if ensemble:
        if not wanted:
            raise HarnessError('--tolerance-from needs solve.json '
                               'verify.reference-env: ensemble members must '
                               'provably be reference runs')
        if len(set(ensemble)) != len(ensemble):
            raise HarnessError('ensemble members must be distinct runs')
        if factor is not None and factor > MAX_FACTOR:
            raise HarnessError(f'--factor {factor} exceeds {MAX_FACTOR}; a '
                               'larger factor would excuse any difference')
        base_nl = namelist.load(run_dir / namelist.CAPTURE_DIR,
                                _replacements(job))
        members = []
        for member in ensemble:
            mdir, mjob, msummary = load_run(solve, member)
            if member == run_id:
                raise HarnessError('the baseline run cannot be its own '
                                   'ensemble member')
            if mjob['exp_id'] != job['exp_id'] or env_name(mjob) != wanted \
                    or msummary.get('status') != 'finished' or \
                    mjob.get('source_dirty') != 'no':
                raise HarnessError(f'ensemble member {member} is not a '
                                   f"finished clean reference run of "
                                   f"{job['exp_id']} from {wanted}")
            differences, _ = namelist.diff(base_nl, namelist.load(
                mdir / namelist.CAPTURE_DIR, _replacements(mjob)),
                list(solve.verify.get('namelist-allow') or [])
                + list(ENSEMBLE_DECOMPOSITION_KEYS))
            if differences:
                raise HarnessError(
                    f'ensemble member {member} ran another configuration: '
                    + '; '.join(f'{k} {a!r} -> {b!r}'
                                for k, a, b in differences[:3]))
            members.append(output_set(msummary))
        try:
            tol, report = tolerance.derive(
                outputs, members,
                factor or tolerance.DEFAULT_FACTOR)
        except ValueError as e:
            raise HarnessError(f'tolerance ensemble: {e}')
        if not report['perturbation_effective']:
            raise HarnessError('every ensemble member is identical to the '
                               'baseline: the perturbation did nothing, so '
                               'the spread is no evidence. Perturb the '
                               'initial state or the decomposition.')
        source = 'ensemble'
    elif rtol is not None or atol is not None:
        tol, source = compare.Tolerances(rtol, atol), 'manual'
    else:
        tol, source = compare.Tolerances(), 'default'
    nl_dest = baseline_namelists(solve, job['exp_id'])
    nl_src = run_dir / namelist.CAPTURE_DIR
    if nl_src.is_dir():
        shutil.copytree(nl_src, nl_dest, dirs_exist_ok=False)
    data = {'exp_id': job['exp_id'], 'run_id': run_id,
            'outputs': outputs, 'platform': _platform(job, summary),
            'manifest': integrity.manifest(outputs),
            'git_commit': job.get('git_commit'),
            'source_dirty': job.get('source_dirty'),
            'build': job.get('build') or {}, 'env': env_name(job),
            'env_dir': job.get('env_dir', ''),
            'exp_root': job.get('exp_root', ''),
            'namelists': sorted(p.name for p in nl_dest.iterdir())
            if nl_dest.is_dir() else [],
            'machine': {k: summary.get(k) for k in (
                'gate', 'load_start', 'gpu_start_pct', 'foreign_cpu_cores',
                'load_max', 'gpu_peak_pct')},
            'rtol': tol.rtol, 'atol': tol.atol,
            'tolerances': tol.to_dict(), 'tolerance_source': source,
            'ensemble': ensemble, 'ensemble_report': report,
            'min_gpu_busy': min_gpu_busy if min_gpu_busy is not None
            else DEFAULT_MIN_GPU_BUSY,
            'metrics': {**{k: summary.get(k) for k in (
                'sdpd_total', 'timer_total_s', 'gpu_busy_frac',
                'gpu_peak_pct', 'wall_s')},
                'sdpd_loop': loop_value(summary, 'sdpd'),
                'timer_loop_s': loop_value(summary, 'timer'),
                'loop_component': loop_component(summary)},
            'set_at': util.utc_now()}
    util.write_json(path, data)
    return path


def format_result(result):
    lines = [f"{'PASS' if result['passed'] else 'FAIL'} {result['run_id']} "
             f"({result['exp_id']}) sdpd_total={result.get('sdpd_total')} "
             f"sdpd_loop={result.get('sdpd_loop')}"]
    marks = {True: 'ok', False: 'FAIL', None: 'WARN'}
    for name, ok, detail in result['checks']:
        lines.append(f'  [{marks[ok]}] {name}: {detail}')
    if 'ledger_id' in result:
        lines.append(f"  ledger: {result['ledger_id']} "
                     + ('canonical' if result.get('canonical') else
                        'NOT canonical (' + (', '.join(result['overrides'])
                                             or 'no reference') + ')'))
    return '\n'.join(lines)
