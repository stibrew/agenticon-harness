"""Physical invariants of a run's output, independent of any reference.

A comparison against a reference proves the port does what the reference
does; it cannot catch a reference and a port that are both wrong, and it is
silent where the tolerance is loose. These checks state what any correct
run of a component must satisfy: fields within physical bounds, conserved quantities
conserved, and (against a reference) drifts no larger than the reference's.

A spec is a list of rules, from solve.json `verify.physics`:

  {"var": "to", "min": -2.5, "max": 40.0}           bounds over finite values
  {"var": "total_salt", "max-rel-drift": 1e-10}     |last - first| / |first|
  {"var": "volume", "match-ref-drift": 1e-12}       |drift_run - drift_ref|

Optional keys: "atol" (a bound is violated only beyond it: a thickness of
-3.7e-20 is round-off, not a sign error) and "file" (fnmatch pattern on the
output path: the rule reads only those files, so a drift is not taken over
monthly means and snapshots concatenated).

or a preset name ("ocean", "atmosphere"). Either applies to every
experiment. Without verify.physics, the presets of the components the run
wrote namelists for apply (harness.components).
A mapping {EXP_ID fnmatch pattern: preset or list} chooses per experiment
(first matching pattern wins): a divergence testbed has no tracers and a
shallow-water run no salinity, so the ocean preset cannot hold for them.
An experiment no pattern matches has no rules. Rules apply to every file holding the
variable; drift is taken along the first axis (time), files concatenated in
path order, of the variable's sum over all other axes. A rule whose variable is in
no output file fails: a spec that silently checks nothing is the hole this
module exists to close.
"""
import fnmatch

from verification import compare

# ICON ocean names (src/ocean/dynamics/mo_ocean_state.f90, sea_ice). Bounds
# are generous physical limits, not climatology: they catch blow-ups, sign
# errors and unit slips, not model bias. Conservation rules are relative to
# the reference's own drift, because ICON's ocean is not exactly conservative
# with every configuration (surface fluxes, relaxation).
OCEAN_DEFAULT = (
    {'var': 'to', 'min': -3.0, 'max': 45.0},
    {'var': 'so', 'min': 0.0, 'max': 50.0},
    {'var': 'conc', 'min': 0.0, 'max': 1.0, 'atol': 1e-12, 'optional': True},
    {'var': 'hi', 'min': 0.0, 'atol': 1e-12, 'optional': True},
    {'var': 'hs', 'min': 0.0, 'atol': 1e-12, 'optional': True},
    {'var': 'total_salt', 'match-ref-drift': 1e-12, 'optional': True},
    {'var': 'volume', 'match-ref-drift': 1e-12, 'optional': True},
)
# AES output names (src/atm_phy_aes, ICON's CMIP-like names). Bounds catch
# blow-ups and sign errors; every rule is optional because output sets
# differ, and check() fails when none of a preset's variables is written.
ATMOSPHERE_DEFAULT = (
    {'var': 'ta', 'min': 150.0, 'max': 350.0, 'optional': True},
    {'var': 'tas', 'min': 170.0, 'max': 340.0, 'optional': True},
    {'var': 'ts', 'min': 150.0, 'max': 360.0, 'optional': True},
    {'var': 'pres_sfc', 'min': 4.0e4, 'max': 1.2e5, 'optional': True},
    {'var': 'hus', 'min': 0.0, 'atol': 1e-12, 'optional': True},
    {'var': 'clw', 'min': 0.0, 'atol': 1e-12, 'optional': True},
    {'var': 'cli', 'min': 0.0, 'atol': 1e-12, 'optional': True},
    {'var': 'clt', 'min': 0.0, 'max': 1.0, 'atol': 1e-9, 'optional': True},
    {'var': 'prw', 'min': 0.0, 'atol': 1e-9, 'optional': True},
)
PRESETS = {'ocean': OCEAN_DEFAULT, 'atmosphere': ATMOSPHERE_DEFAULT}


def default_spec(components):
    """The presets of the given components (harness.components names)."""
    from harness.components import COMPONENTS
    rules = []
    for name in components:
        preset = COMPONENTS.get(name, {}).get('physics')
        if preset:
            rules += [dict(r) for r in PRESETS[preset]]
    return rules


def spec_from(value, exp_id=''):
    """A list of rules from a solve.json value for experiment exp_id.

    value is a preset name, a list of rules, or a mapping of EXP_ID patterns
    to either.
    """
    if isinstance(value, dict):
        for pattern, rules in value.items():
            if fnmatch.fnmatchcase(exp_id or '', pattern):
                return spec_from(rules)
        return []
    if not value:
        return []
    if isinstance(value, str):
        if value not in PRESETS:
            raise ValueError(f'unknown physics preset {value!r}; have '
                             + ', '.join(PRESETS))
        return [dict(r) for r in PRESETS[value]]
    return [dict(r) for r in value]


def _find(files, name, pattern=None):
    """(where, [DataArray, ...]) of every file holding `name`, in path order,
    or None. A rule applies to all of them: with one file per output
    interval, checking the first would check the first interval only.
    pattern (the rule's "file") restricts the files."""
    found = []
    for rel in sorted(files):
        if pattern and not fnmatch.fnmatchcase(rel, pattern):
            continue
        for group, ds in compare.open_datasets(files[rel]).items():
            if name in ds.data_vars:
                found.append((f'{rel}:{group}', ds[name]))
    if not found:
        return None
    where = found[0][0] if len(found) == 1 else f'{len(found)} files'
    return where, [d for _, d in found]


def _series(np, data):
    values = np.asarray(data.values, dtype=float)
    if values.ndim == 0:
        return values.reshape(1)
    if values.ndim == 1:
        return values
    return np.nansum(values.reshape(values.shape[0], -1), axis=1)


def _drift(np, parts):
    """Relative drift over the time axis of all parts, concatenated."""
    series = np.concatenate([_series(np, d) for d in parts])
    finite = series[np.isfinite(series)]
    if finite.size < 2:
        return None
    # A monitor written as exactly 0 before the first step (total_salt of
    # the #7 OMIP runs) is not the start of the series: dividing by it gave
    # inf, and inf - inf against a reference fails as NaN.
    nonzero = np.flatnonzero(finite)
    if nonzero.size < 2:
        return 0.0 if nonzero.size == 0 else None
    finite = finite[nonzero[0]:]
    first, last = finite[0], finite[-1]
    return float(abs(last - first) / abs(first))


def check(files, spec, ref_files=None):
    """[(name, ok, detail)] for every rule; ok is False on a violation.

    files and ref_files map relative output paths to absolute paths, as in
    compare.compare_output_sets.
    """
    np = compare._numpy()
    results = []
    for rule in spec:
        name = rule.get('var', '')
        label = f'physics {name}'
        found = _find(files, name, rule.get('file'))
        if found is None:
            if rule.get('optional'):
                continue
            results.append((label, False, 'variable in no output file'))
            continue
        where, data = found
        finite = np.concatenate([
            v[np.isfinite(v)] for v in
            (np.asarray(d.values, dtype=float).ravel() for d in data)])
        if 'min' in rule or 'max' in rule:
            if finite.size == 0:
                results.append((f'{label} bounds', False,
                                f'{where}: no finite value'))
            else:
                lo, hi = float(finite.min()), float(finite.max())
                slack = float(rule.get('atol', 0.0))
                ok = (('min' not in rule or lo >= rule['min'] - slack)
                      and ('max' not in rule or hi <= rule['max'] + slack))
                results.append((f'{label} bounds', ok,
                                f'{where}: [{lo:.6g}, {hi:.6g}] within '
                                f"[{rule.get('min', '-inf')}, "
                                f"{rule.get('max', 'inf')}]"))
        if 'max-rel-drift' in rule:
            drift = _drift(np, data)
            ok = drift is not None and drift <= rule['max-rel-drift']
            results.append((f'{label} drift', ok,
                            f'{where}: rel drift {drift} (limit '
                            f"{rule['max-rel-drift']})" if drift is not None
                            else f'{where}: fewer than two time steps'))
        if 'match-ref-drift' in rule:
            if not ref_files:
                results.append((f'{label} drift vs ref', None,
                                'no reference to compare drift against'))
                continue
            ref_found = _find(ref_files, name, rule.get('file'))
            if ref_found is None:
                results.append((f'{label} drift vs ref', False,
                                'variable not in the reference output'))
                continue
            a, b = _drift(np, data), _drift(np, ref_found[1])
            if a is None or b is None:
                results.append((f'{label} drift vs ref', False,
                                f'fewer than two time steps (run {a}, '
                                f'ref {b})'))
                continue
            ok = abs(a - b) <= rule['match-ref-drift']
            results.append((f'{label} drift vs ref', ok,
                            f'run {a:.3g} vs ref {b:.3g} (limit '
                            f"{rule['match-ref-drift']})"))
    if spec and not results:
        results.append(('physics', False, 'none of the '
                        f'{len(spec)} rule variables is in any output file'))
    return results
