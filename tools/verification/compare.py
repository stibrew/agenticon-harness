"""Field-by-field comparison of two model outputs (NetCDF or zarr stores).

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


def open_datasets(path):
    """{group: xarray.Dataset} for a .nc file or a (grouped) .zarr store.

    An ungrouped source is keyed ROOT_GROUP so that two files with
    different names still line up.
    """
    import xarray as xr
    path = Path(path)
    if path.suffix == '.zarr' or (path / 'zarr.json').exists() or (
            path / '.zgroup').exists():
        import zarr
        root = zarr.open_group(str(path), mode='r')
        groups = list(root.group_keys())
        if not groups:
            return {ROOT_GROUP: xr.open_zarr(str(path), consolidated=False,
                                             decode_times=False)}
        return {g: xr.open_zarr(str(path), group=g, consolidated=False,
                                decode_times=False) for g in groups}
    return {ROOT_GROUP: xr.open_dataset(path, decode_times=False)}


def compare_datasets(ref, run, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL,
                     variables=None):
    """Per-variable max abs/rel difference and mismatch count."""
    np = _numpy()
    result = {'variables': {}, 'missing': [], 'passed': True}
    names = variables or [n for n in ref.data_vars
                          if np.issubdtype(ref[n].dtype, np.number)]
    for name in names:
        if name not in run:
            result['missing'].append(name)
            result['passed'] = False
            continue
        a = np.asarray(ref[name].values, dtype=float)
        b = np.asarray(run[name].values, dtype=float)
        if a.shape != b.shape:
            result['variables'][name] = {'shape_ref': a.shape,
                                         'shape_run': b.shape, 'ok': False}
            result['passed'] = False
            continue
        diff = np.abs(a - b)
        with np.errstate(invalid='ignore', divide='ignore'):
            rel = diff / np.maximum(np.abs(a), 1e-300)
        close = np.isclose(a, b, rtol=rtol, atol=atol, equal_nan=True)
        entry = {'max_abs': float(np.nanmax(diff)) if diff.size else 0.0,
                 'max_rel': float(np.nanmax(rel)) if rel.size else 0.0,
                 'n_mismatch': int((~close).sum()), 'n': int(a.size),
                 'nan_ref': int(np.isnan(a).sum()),
                 'nan_run': int(np.isnan(b).sum())}
        entry['ok'] = entry['n_mismatch'] == 0
        result['variables'][name] = entry
        if not entry['ok']:
            result['passed'] = False
    return result


def compare_outputs(ref_path, run_path, rtol=DEFAULT_RTOL, atol=DEFAULT_ATOL,
                    variables=None):
    """Compares every group of two outputs; returns {group: comparison}."""
    ref_groups = open_datasets(ref_path)
    run_groups = open_datasets(run_path)
    result = {'groups': {}, 'passed': True}
    for label, ref in ref_groups.items():
        if label not in run_groups:
            result['groups'][label] = {'missing_group': True, 'passed': False}
            result['passed'] = False
            continue
        comparison = compare_datasets(ref, run_groups[label], rtol, atol,
                                      variables)
        result['groups'][label] = comparison
        result['passed'] = result['passed'] and comparison['passed']
    return result


def worst(result):
    """(group, variable, entry) with the largest max_rel, for a one-liner."""
    best = None
    for group, comparison in result.get('groups', {}).items():
        for name, entry in comparison.get('variables', {}).items():
            score = entry.get('max_rel', 0.0)
            if best is None or score > best[2].get('max_rel', 0.0):
                best = (group, name, entry)
    return best
