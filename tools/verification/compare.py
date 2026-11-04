"""Field-by-field comparison of model outputs (NetCDF files or zarr stores).

The comparison is written so that it cannot pass by omission. Each of these
is a failure, not a silent pass:

- nothing was compared (no numeric variable, an empty output set, a
  `variables` filter that names nothing that exists);
- a reference variable has no finite value at all (an all-NaN or all-fill
  field compares equal to anything NaN, so it proves nothing);
- a coordinate (time axis, levels, cell centres) differs: a run that wrote
  the wrong time steps would otherwise compare its fields against other ones;
- a reference file, group or variable is missing from the run;
- the run and the reference are the same file.

Tolerances are per variable (Tolerances): a default pair (rtol, atol) and
overrides by variable name, typically derived from an ensemble of reference
runs (verification.tolerance) rather than chosen by hand.

numpy is imported lazily so the harness CLIs (icon, harness) load and run
without the scientific stack; a comparison that actually needs numpy fails
with a clear message instead of taking the whole tool down at import time.
"""
from pathlib import Path

DEFAULT_RTOL = 1e-6
DEFAULT_ATOL = 1e-9

ROOT_GROUP = 'root'


def _numpy():
    try:
        import numpy as np
    except ImportError as e:  # pragma: no cover - depends on the environment
        raise RuntimeError(
            'output comparison needs numpy; install it in the environment '
            'that runs `icon verify` (numpy, xarray, zarr)') from e
    return np


class Tolerances:
    """Default (rtol, atol) plus per-variable overrides.

    Serialised as {"default": {"rtol": r, "atol": a},
                   "variables": {"to": {"rtol": r, "atol": a}, ...}}.
    """

    def __init__(self, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL, variables=None):
        self.rtol = DEFAULT_RTOL if rtol is None else float(rtol)
        self.atol = DEFAULT_ATOL if atol is None else float(atol)
        self.variables = dict(variables or {})

    @classmethod
    def from_dict(cls, data):
        data = data or {}
        default = data.get('default') or {}
        return cls(default.get('rtol'), default.get('atol'),
                   data.get('variables'))

    def to_dict(self):
        return {'default': {'rtol': self.rtol, 'atol': self.atol},
                'variables': self.variables}

    def for_variable(self, name):
        entry = self.variables.get(name) or {}
        return (float(entry.get('rtol', self.rtol)),
                float(entry.get('atol', self.atol)))

    def loosest(self):
        """(max rtol, max atol) over the default and every override."""
        rtols = [self.rtol] + [float(v.get('rtol', self.rtol))
                               for v in self.variables.values()]
        atols = [self.atol] + [float(v.get('atol', self.atol))
                               for v in self.variables.values()]
        return max(rtols), max(atols)


def _as_tolerances(tol, atol=None):
    if isinstance(tol, Tolerances):
        return tol
    return Tolerances(tol, atol)


def is_store(path):
    path = Path(path)
    return path.suffix == '.zarr' or (path / 'zarr.json').exists() or (
        path / '.zgroup').exists()


def open_datasets(path):
    """{group: xarray.Dataset} for a .nc file or a (grouped) .zarr store.

    An ungrouped source is keyed ROOT_GROUP so that two files with
    different names still line up.
    """
    import xarray as xr
    path = Path(path)
    if is_store(path):
        import zarr
        root = zarr.open_group(str(path), mode='r')
        groups = list(root.group_keys())
        if not groups:
            return {ROOT_GROUP: xr.open_zarr(str(path), consolidated=False,
                                             decode_times=False)}
        return {g: xr.open_zarr(str(path), group=g, consolidated=False,
                                decode_times=False) for g in groups}
    return {ROOT_GROUP: xr.open_dataset(path, decode_times=False)}


def _numeric(np, ds, name):
    return np.issubdtype(ds[name].dtype, np.number)


def _compare_coords(np, ref, run):
    """{coord: entry} for every numeric reference coordinate; exact match."""
    out = {}
    for name in ref.coords:
        if not _numeric(np, ref, name):
            continue
        if name not in run.coords and name not in run:
            out[name] = {'ok': False, 'reason': 'missing in run'}
            continue
        a = np.asarray(ref[name].values, dtype=float)
        b = np.asarray(run[name].values, dtype=float)
        if a.shape != b.shape:
            out[name] = {'ok': False, 'reason':
                         f'shape {a.shape} vs {b.shape}'}
            continue
        equal = bool(np.array_equal(a, b, equal_nan=True))
        out[name] = {'ok': equal, 'reason': '' if equal else
                     f'values differ (max abs '
                     f'{float(np.nanmax(np.abs(a - b))) if a.size else 0:.3g})'}
    return out


def compare_datasets(ref, run, rtol=None, atol=None, variables=None):
    """Per-variable max abs/rel difference and mismatch count.

    `rtol` is a Tolerances, or a plain rtol used with `atol` (0.1 API). `variables` restricts the comparison; a name that is not in the
    reference is reported in 'unknown', which the caller treats as a failure
    when no other group or file has it either.
    """
    np = _numpy()
    tol = _as_tolerances(rtol if rtol is not None else DEFAULT_RTOL,
                         atol if atol is not None else DEFAULT_ATOL)
    result = {'variables': {}, 'missing': [], 'extra': [], 'unknown': [],
              'coords': {}, 'passed': True, 'n_compared': 0}
    numeric = [n for n in ref.data_vars if _numeric(np, ref, n)]
    if variables:
        names = [n for n in variables if n in ref.data_vars]
        result['unknown'] = [n for n in variables if n not in ref.data_vars]
    else:
        names = numeric
        result['extra'] = sorted(n for n in run.data_vars
                                 if n not in ref.data_vars)
    result['coords'] = _compare_coords(np, ref, run)
    if not all(c['ok'] for c in result['coords'].values()):
        result['passed'] = False
    for name in names:
        if name not in run:
            result['missing'].append(name)
            result['passed'] = False
            continue
        a = np.asarray(ref[name].values, dtype=float)
        b = np.asarray(run[name].values, dtype=float)
        if a.shape != b.shape:
            result['variables'][name] = {'shape_ref': a.shape,
                                         'shape_run': b.shape, 'ok': False,
                                         'reason': 'shape differs'}
            result['passed'] = False
            continue
        rtol, var_atol = tol.for_variable(name)
        finite_ref = np.isfinite(a)
        diff = np.abs(a - b)
        with np.errstate(invalid='ignore', divide='ignore'):
            rel = diff / np.maximum(np.abs(a), 1e-300)
        close = np.isclose(a, b, rtol=rtol, atol=var_atol, equal_nan=True)
        entry = {'max_abs': float(np.nanmax(diff)) if np.isfinite(
                     diff).any() else 0.0,
                 'max_rel': float(np.nanmax(rel)) if np.isfinite(
                     rel).any() else 0.0,
                 'n_mismatch': int((~close).sum()), 'n': int(a.size),
                 'n_finite_ref': int(finite_ref.sum()),
                 'nan_ref': int(np.isnan(a).sum()),
                 'nan_run': int(np.isnan(b).sum()),
                 'rtol': rtol, 'atol': var_atol}
        entry['ok'] = entry['n_mismatch'] == 0
        entry['reason'] = '' if entry['ok'] else 'outside tolerance'
        if a.size and not finite_ref.any():
            entry['ok'] = False
            entry['reason'] = ('reference has no finite value: the field '
                               'proves nothing; drop it from the output or '
                               'fix the reference')
        result['variables'][name] = entry
        result['n_compared'] += 1
        if not entry['ok']:
            result['passed'] = False
    return result


def compare_outputs(ref_path, run_path, rtol=None, atol=None, variables=None):
    """Compares every group of two outputs; returns {group: comparison}."""
    tol = _as_tolerances(rtol if rtol is not None else DEFAULT_RTOL,
                         atol if atol is not None else DEFAULT_ATOL)
    result = {'groups': {}, 'passed': True, 'n_compared': 0, 'errors': []}
    if Path(ref_path).resolve() == Path(run_path).resolve():
        result['errors'].append(f'run and reference are the same path: '
                                f'{run_path}')
        result['passed'] = False
        return result
    ref_groups = open_datasets(ref_path)
    run_groups = open_datasets(run_path)
    for label, ref in ref_groups.items():
        if label not in run_groups:
            result['groups'][label] = {'missing_group': True, 'passed': False}
            result['passed'] = False
            continue
        comparison = compare_datasets(ref, run_groups[label], tol,
                                      variables=variables)
        result['groups'][label] = comparison
        result['n_compared'] += comparison['n_compared']
        result['passed'] = result['passed'] and comparison['passed']
    if variables:
        seen = {v for c in result['groups'].values()
                for v in c.get('variables', {})}
        unknown = [v for v in variables if v not in seen]
        if unknown:
            result['errors'].append('requested variable(s) not in the '
                                    'reference: ' + ', '.join(unknown))
            result['passed'] = False
    if result['n_compared'] == 0:
        result['errors'].append('no numeric variable was compared')
        result['passed'] = False
    return result


def compare_output_sets(ref_files, run_files, tol=None, variables=None):
    """Compares two sets of outputs keyed by relative path.

    ref_files and run_files map a relative path (as written under the
    experiment's output directory) to its absolute path. Every reference file
    must exist in the run; extra run files are reported, not failed (a port
    may write more diagnostics). An empty reference set fails.
    """
    tol = tol if isinstance(tol, Tolerances) else Tolerances()
    result = {'files': {}, 'missing_files': [], 'extra_files': [],
              'errors': [], 'passed': True, 'n_compared': 0}
    if not ref_files:
        result['errors'].append('the reference has no output files')
        result['passed'] = False
        return result
    result['extra_files'] = sorted(set(run_files) - set(ref_files))
    for rel in sorted(ref_files):
        if rel not in run_files:
            result['missing_files'].append(rel)
            result['passed'] = False
            continue
        try:
            comparison = compare_outputs(ref_files[rel], run_files[rel], tol)
        except Exception as e:  # unreadable file: a failure, not a crash
            comparison = {'groups': {}, 'passed': False, 'n_compared': 0,
                          'errors': [f'comparison failed: {e!r}']}
        if variables:
            comparison = _restrict(comparison, variables)
        result['files'][rel] = comparison
        result['n_compared'] += comparison['n_compared']
        result['passed'] = result['passed'] and comparison['passed']
    if variables:
        seen = {v for c in result['files'].values()
                for g in c.get('groups', {}).values()
                for v in g.get('variables', {})}
        unknown = [v for v in variables if v not in seen]
        if unknown:
            result['errors'].append('requested variable(s) in no reference '
                                    'file: ' + ', '.join(unknown))
            result['passed'] = False
    if result['n_compared'] == 0:
        result['errors'].append('no numeric variable was compared')
        result['passed'] = False
    return result


def _restrict(comparison, variables):
    """A file comparison reduced to the requested variables."""
    wanted = set(variables)
    out = {'groups': {}, 'passed': True, 'n_compared': 0,
           'errors': list(comparison.get('errors', []))}
    for label, group in comparison.get('groups', {}).items():
        kept = {n: e for n, e in group.get('variables', {}).items()
                if n in wanted}
        coords_ok = all(c['ok'] for c in group.get('coords', {}).values())
        missing = [n for n in group.get('missing', []) if n in wanted]
        passed = coords_ok and not missing and all(
            e.get('ok') for e in kept.values()) and not group.get(
            'missing_group')
        out['groups'][label] = {**group, 'variables': kept,
                                'missing': missing, 'passed': passed,
                                'n_compared': len(kept)}
        out['n_compared'] += len(kept)
        out['passed'] = out['passed'] and passed
    return out


def iter_entries(result):
    """(where, variable, entry) over a compare_outputs or _output_sets result."""
    files = result.get('files')
    if files is None:
        files = {'': result}
    for rel, comparison in files.items():
        for group, c in comparison.get('groups', {}).items():
            for name, entry in c.get('variables', {}).items():
                where = '/'.join(p for p in (rel, group) if p and
                                 p != ROOT_GROUP) or ROOT_GROUP
                yield where, name, entry


def failures(result):
    """Human-readable reasons a comparison failed, most important first."""
    out = list(result.get('errors', []))
    out += [f'missing file {f}' for f in result.get('missing_files', [])]
    files = result.get('files')
    if files is None:
        files = {'': result}
    for rel, comparison in files.items():
        out += [f'{rel}: {e}' for e in comparison.get('errors', [])
                if e not in out]
        for group, c in comparison.get('groups', {}).items():
            where = '/'.join(p for p in (rel, group) if p and
                             p != ROOT_GROUP) or ROOT_GROUP
            if c.get('missing_group'):
                out.append(f'{where}: group missing in run')
            out += [f'{where}/{n}: missing in run'
                    for n in c.get('missing', [])]
            out += [f'{where}: coordinate {n} {e["reason"]}'
                    for n, e in c.get('coords', {}).items() if not e['ok']]
    out += [f'{w}/{n}: {e.get("reason") or "outside tolerance"}'
            for w, n, e in iter_entries(result) if not e.get('ok')]
    return out


def worst(result):
    """(where, variable, entry) with the largest max_rel, for a one-liner."""
    best = None
    for where, name, entry in iter_entries(result):
        score = entry.get('max_rel', 0.0)
        if best is None or score > best[2].get('max_rel', 0.0):
            best = (where, name, entry)
    return best
