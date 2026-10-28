"""The checks icon verify applies to a registered run."""
from pathlib import Path

from harness import HarnessError, machine, registry, util
from verification import compare, logcheck

DEFAULT_MIN_GPU_BUSY = 0.5
# A run compared against a reference may be this much slower before it fails.
# The task is to find the fastest configuration, so a result that is slower
# than the reference beyond noise must not pass: without this, "it passed"
# becomes the bar and quality drifts down over a long task. Percent.
DEFAULT_MAX_SLOWDOWN_PCT = 3.0
# solve.json verify block overrides, see Solve.verify.
VERIFY_DEFAULTS = {'max-slowdown-pct': DEFAULT_MAX_SLOWDOWN_PCT}


def baseline_path(solve, exp_id):
    return solve.root / 'tests' / 'baseline' / f'{exp_id}.json'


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
    for row in registry.rows(solve.registry):
        if row.get('run_id') == run_id:
            return row
    return {}


def verify(solve, run_id, ref=None, baseline=False, rtol=None, atol=None,
           min_gpu_busy=None, variables=None, timing=False,
           max_slowdown_pct=None, strict_timing=None):
    """Returns {'passed': bool, 'checks': [(name, ok, detail)], ...}.

    ok is None for a warning, which does not fail the run. A comparison
    against a reference or baseline is a performance claim: a slowdown beyond
    max_slowdown_pct fails it (D2), and timing warnings (mixed optimisation
    levels, other load) fail it unless strict_timing is False (D3). Without a
    reference there is nothing to compare, so timing stays a warning.
    """
    run_dir, job, summary = load_run(solve, run_id)
    base = util.read_json(baseline_path(solve, job['exp_id'])) if baseline \
        else None
    if baseline and not base:
        raise HarnessError(f'no baseline for {job["exp_id"]}; set one with '
                           'icon verify <run> --set-baseline')
    rtol = rtol if rtol is not None else (base or {}).get(
        'rtol', compare.DEFAULT_RTOL)
    atol = atol if atol is not None else (base or {}).get(
        'atol', compare.DEFAULT_ATOL)
    min_busy = min_gpu_busy if min_gpu_busy is not None else (
        base or {}).get('min_gpu_busy', DEFAULT_MIN_GPU_BUSY)
    if max_slowdown_pct is None:
        max_slowdown_pct = solve.verify.get('max-slowdown-pct',
                                            DEFAULT_MAX_SLOWDOWN_PCT)
    # A speed claim is any run checked against a reference; timing is fatal
    # there by default (D3) and a warning otherwise.
    compared = bool(ref or baseline)
    strict = compared if strict_timing is None else strict_timing
    checks = []

    def check(name, ok, detail):
        checks.append((name, None if ok is None else bool(ok), detail))

    check('finished', summary.get('status') == 'finished',
          f"status={summary.get('status')} rc={summary.get('rc')}")
    check('completion marker', summary.get('finished_marker'),
          'found' if summary.get('finished_marker') else 'not in run.log')
    check('no abort', not summary.get('aborted'),
          '; '.join(summary.get('abort_lines') or []) or 'none')
    check('no NaN', not summary.get('nan_lines'),
          '; '.join(summary.get('nan_lines') or []) or 'none')
    check('timer report', summary.get('timer_total_s') is not None,
          f"total={summary.get('timer_total_s')} "
          f"integrate_nh={summary.get('timer_integrate_nh_s')}")
    build = job.get('build') or {}
    check('source clean', job.get('source_dirty') == 'no',
          f"commit {job.get('git_commit')} dirty={job.get('source_dirty')}"
          + (f" (executable of {build.get('build_id')})" if build else
             ' (from the checkout at run time; no build stamp)'))
    busy = summary.get('gpu_busy_frac')
    check('gpu busy', busy is not None and busy >= min_busy,
          f'gpu_busy_frac={busy} (min {min_busy}, peak '
          f"{summary.get('gpu_peak_pct')}%, {summary.get('gpu_samples')} "
          'samples)')
    result = {'run_id': run_id, 'exp_id': job['exp_id'], 'checks': checks,
              'sdpd_total': summary.get('sdpd_total'),
              'sdpd_integrate': summary.get('sdpd_integrate'),
              'max_slowdown_pct': max_slowdown_pct,
              'output': summary.get('output', '')}
    ref_output, ref_label = None, ''
    reasons = timing_reasons(solve, job, summary)
    if base:
        ref_output, ref_label = base.get('output'), f"baseline {base.get('run_id')}"
        _sdpd_check(check, summary, base.get('metrics', {}), ref_label,
                    max_slowdown_pct)
        reasons += timing_reasons(solve, job, summary, base, base.get(
            'machine', {}), ref_label)
    if ref:
        _, ref_job, ref_summary = load_run(solve, ref)
        ref_output, ref_label = ref_summary.get('output'), f'run {ref}'
        if ref_job['exp_id'] != job['exp_id']:
            check('same experiment', False,
                  f"{ref_job['exp_id']} vs {job['exp_id']}")
        _sdpd_check(check, summary, ref_summary, ref_label, max_slowdown_pct)
        reasons += timing_reasons(solve, job, summary, ref_job, ref_summary,
                                  ref_label)
    check('timing comparable', (False if strict else None) if reasons else True,
          '; '.join(reasons) or _levels_text(build.get('flags', {})))
    if ref_output:
        _output_check(check, result, summary.get('output'), ref_output,
                      ref_label, rtol, atol, variables)
    result['passed'] = all(ok is not False for _, ok, _ in checks)
    return result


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
        diff = machine.flag_differences(flags, ref_build['flags'])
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


def _sdpd_check(check, summary, ref_metrics, label, max_slowdown_pct):
    """Fails a run that is slower than the reference beyond the threshold.

    Only slowdown fails: getting faster is the goal. A missing reference
    metric is a warning, not a failure, so a baseline without timings does
    not block verification for another reason.
    """
    for key in ('sdpd_total', 'sdpd_integrate'):
        a, b = summary.get(key), ref_metrics.get(key)
        if not a or not b:
            check(f'{key} vs {label}', None, f'{a} vs {b} (not comparable)')
            continue
        change = (a - b) / b * 100
        ok = None if max_slowdown_pct is None else change >= -max_slowdown_pct
        check(f'{key} vs {label}', ok,
              f'{a} vs {b} ({change:+.1f}%; limit -{max_slowdown_pct}%)')


def _output_check(check, result, output, ref_output, label, rtol, atol,
                  variables):
    if not output or not Path(output).exists():
        check(f'output vs {label}', False, f'run output missing: {output!r}')
        return
    if not ref_output or not Path(ref_output).exists():
        check(f'output vs {label}', False,
              f'reference output missing: {ref_output!r}')
        return
    try:
        comparison = compare.compare_outputs(ref_output, output, rtol, atol,
                                             variables)
    except Exception as e:  # any reader failure is a failed check, not a crash
        check(f'output vs {label}', False, f'comparison failed: {e!r}')
        return
    result['comparison'] = comparison
    bad = [(g, v) for g, c in comparison['groups'].items()
           for v, e in c.get('variables', {}).items() if not e.get('ok')]
    missing = [(g, v) for g, c in comparison['groups'].items()
               for v in c.get('missing', [])]
    top = compare.worst(comparison)
    detail = (f'rtol={rtol} atol={atol}; '
              + (f'worst {top[0]}/{top[1]} max_rel={top[2].get("max_rel"):.3g}'
                 if top else 'no numeric variables')
              + (f'; {len(bad)} variable(s) outside tolerance: '
                 + ', '.join(f'{g}/{v}' for g, v in bad[:5]) if bad else '')
              + (f'; missing: ' + ', '.join(f'{g}/{v}' for g, v in missing[:5])
                 if missing else ''))
    check(f'output vs {label}', comparison['passed'], detail)


def set_baseline(solve, run_id, rtol=None, atol=None, min_gpu_busy=None):
    """Stores run_id as the known-good reference for its experiment."""
    _, job, summary = load_run(solve, run_id)
    if summary.get('status') != 'finished':
        raise HarnessError(f'{run_id} did not finish; not a baseline')
    data = {'exp_id': job['exp_id'], 'run_id': run_id,
            'output': summary.get('output', ''),
            'git_commit': job.get('git_commit'),
            'source_dirty': job.get('source_dirty'),
            'build': job.get('build') or {},
            'machine': {k: summary.get(k) for k in (
                'gate', 'load_start', 'gpu_start_pct', 'foreign_cpu_cores',
                'load_max', 'gpu_peak_pct')},
            'rtol': rtol if rtol is not None else compare.DEFAULT_RTOL,
            'atol': atol if atol is not None else compare.DEFAULT_ATOL,
            'min_gpu_busy': min_gpu_busy if min_gpu_busy is not None
            else DEFAULT_MIN_GPU_BUSY,
            'metrics': {k: summary.get(k) for k in (
                'sdpd_total', 'sdpd_integrate', 'timer_total_s',
                'timer_integrate_nh_s', 'gpu_busy_frac', 'gpu_peak_pct',
                'wall_s')},
            'set_at': util.utc_now()}
    path = baseline_path(solve, job['exp_id'])
    util.write_json(path, data)
    return path


def format_result(result):
    lines = [f"{'PASS' if result['passed'] else 'FAIL'} {result['run_id']} "
             f"({result['exp_id']}) sdpd_total={result.get('sdpd_total')} "
             f"sdpd_integrate={result.get('sdpd_integrate')}"]
    marks = {True: 'ok', False: 'FAIL', None: 'WARN'}
    for name, ok, detail in result['checks']:
        lines.append(f'  [{marks[ok]}] {name}: {detail}')
    if result.get('output'):
        lines.append(f"  output: {result['output']}")
    return '\n'.join(lines)
