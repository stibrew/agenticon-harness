"""Append-only CSV registries (runs.csv, builds.csv, session_stats.csv).

The header line in the file defines the columns; lines starting with '#'
are comments.
"""
import csv
from pathlib import Path

from harness import HarnessError, util

# Canonical columns, so `harness init` can seed an empty registry and every
# writer agrees on the order. Apache-style: change these only with a migration.
RUN_COLUMNS = ['run_id', 'recorded_utc', 'exp_id', 'status', 'change',
               'previous_run', 'git_commit', 'source_dirty', 'sim_start',
               'time_step_s', 'steps', 'simulated_s', 'timer_total_s',
               'timer_loop_s', 'sdpd_total', 'sdpd_loop', 'loop_component',
               'components', 'machine', 'gpu_samples', 'gpu_busy_frac',
               'gpu_peak_pct', 'dataset', 'record', 'notes']
BUILD_COLUMNS = ['build_id', 'recorded_utc', 'step', 'git_commit',
                 'source_dirty', 'branch', 'env_dir', 'duration_s', 'status',
                 'log']


def header(path):
    with open(path, newline='') as f:
        for line in f:
            if line.strip() and not line.startswith('#'):
                return [c.strip() for c in line.rstrip('\n').split(',')]
    raise HarnessError(f'{path}: no header line')


def ensure_header(path, columns):
    path = Path(path)
    if not path.exists() or not path.read_text().strip():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(','.join(columns) + '\n')


def rows(path):
    path = Path(path)
    if not path.exists():
        return []
    with open(path, newline='') as f:
        lines = [l for l in f if l.strip() and not l.startswith('#')]
    return list(csv.DictReader(lines, skipinitialspace=True))


def append(path, row):
    """Writes row (a dict) in header order; unknown keys are ignored."""
    columns = header(path)
    with open(path, 'a', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction='ignore',
                                lineterminator='\n')
        writer.writerow({c: _cell(row.get(c, '')) for c in columns})


def _cell(value):
    if value is None:
        return ''
    if isinstance(value, float):
        return f'{value:.6g}'
    return value


def last_run_id(path):
    found = rows(path)
    return found[-1]['run_id'] if found else ''


def find_row(path, key, value):
    """The first row whose `key` equals `value`, or None."""
    for row in rows(path):
        if row.get(key) == value:
            return row
    return None


def ids_since(path, id_key, since):
    """The `id_key` of every row recorded after the ISO timestamp `since`."""
    return [row.get(id_key, '?') for row in rows(path)
            if row.get('recorded_utc', '') > since]


def new_run_id(prefix):
    return f'{prefix}-{util.stamp()}'
