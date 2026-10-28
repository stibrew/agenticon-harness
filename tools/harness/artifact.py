"""Emit a session's artifacts as one persistable, provenance-tagged directory.

The harness is a template: a session runs on top of it and produces state
(lab_record/, deliverables, run registries) that should not be committed to
the template. This writes that state into a single artifact directory next to
the implementation repo named by solve.json `output.target-repo`, with a
provenance.json that records exactly what produced it. The user decides
whether to git-commit that directory in the target repo.
"""
import shutil
from pathlib import Path

from harness import HarnessError, gitutil, registry, util
from harness.config import Solve

ARTIFACTS_DIR = 'harness-artifacts'

# Parts of the lab record that are ephemeral (large or reproducible) and are
# not copied into the artifact.
EPHEMERAL_GLOBS = ('runs/*/run.log', 'runs/*/runner.log',
                   'runs/*/gpu_samples.csv', 'runs/*/*.nc', 'runs/*/*.zarr',
                   'builds/*/build.log')


def artifact_root(solve):
    """The directory the artifact tree is written under."""
    return solve.output_target_repo or (solve.root / 'workspace' / 'output')


def artifact_dir(solve, session_id):
    """<target>/harness-artifacts/<task-name>/<session-id>/."""
    name = solve.name or 'task'
    return artifact_root(solve) / ARTIFACTS_DIR / name / session_id


def provenance(solve, session_id):
    """What produced the artifact, as a dict and as a JSON file."""
    source = solve.icon_source_dir
    source_state = {}
    if source and (source / 'configure').is_file():
        source_state = {
            'icon_source_dir': str(source),
            'icon_git_commit': gitutil.head(source),
            'icon_dirty': 'yes' if gitutil.is_dirty(source) else 'no',
            'icon_branch': gitutil.current_branch(source)}
    runs = registry.rows(solve.registry)
    builds = registry.rows(solve.builds_registry)
    return {
        'harness_version': _read(solve.root / 'VERSION'),
        'harness_git_commit': gitutil.head(solve.root),
        'harness_dirty': 'yes' if gitutil.is_dirty(solve.root) else 'no',
        'task': solve.name,
        'session_id': session_id,
        'emitted': util.utc_now(),
        'run_ids': [r.get('run_id') for r in runs],
        'build_ids': [b.get('build_id') for b in builds],
        'run_count': len(runs),
        'build_count': len(builds),
        **source_state}


def emit(solve, session_id, dest=None, include_runs=True):
    """Writes the artifact directory; returns its path and a summary.

    `dest` overrides solve.json output.target-repo. Copies solve.json, the
    lab record (minus the ephemeral files), the deliverables and the session
    stats row, and writes provenance.json. Idempotent: a second emit for the
    same session overwrites the directory.
    """
    root = solve.root
    if not session_id:
        raise HarnessError('no session id; start a session first')
    out = Path(dest).resolve() if dest else artifact_dir(solve, session_id)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    _copy_file(root / 'solve.json', out / 'solve.json')
    _copy_lab_record(solve, out / 'lab_record', include_runs)
    _copy_tree(root / 'workspace' / 'output', out / 'deliverables')
    _copy_session_row(solve, session_id, out / 'session_stats.csv')
    util.write_json(out / 'provenance.json', provenance(solve, session_id))
    return out, {'files': sum(1 for _ in out.rglob('*') if _.is_file()),
                 'target': str(out)}


def _copy_lab_record(solve, dest, include_runs):
    src = solve.run_root
    if not src.is_dir():
        return
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(
        '__pycache__', '*.pyc', 'harvest', 'sessions'))
    if not include_runs:
        shutil.rmtree(dest / 'runs', ignore_errors=True)
        shutil.rmtree(dest / 'builds', ignore_errors=True)
    else:
        for pattern in EPHEMERAL_GLOBS:
            for path in dest.glob(pattern):
                path.unlink(missing_ok=True)


def _copy_session_row(solve, session_id, dest):
    import csv
    from harness import stats
    rows = registry.rows(solve.root / stats.STATS)
    mine = [r for r in rows if r.get('session_id') == session_id]
    if not mine:
        return
    columns = list(mine[0].keys())
    with open(dest, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(mine)


def _copy_file(src, dest):
    if Path(src).is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)


def _copy_tree(src, dest):
    if Path(src).is_dir() and any(Path(src).iterdir()):
        shutil.copytree(
            src, dest, dirs_exist_ok=True,
            ignore=shutil.ignore_patterns('.gitkeep', ARTIFACTS_DIR))


def _read(path):
    try:
        return Path(path).read_text().strip()
    except FileNotFoundError:
        return ''


def load_manifest(path):
    """The provenance.json of an artifact directory, or {}."""
    data = util.read_json(Path(path) / 'provenance.json', {})
    return data if isinstance(data, dict) else {}
