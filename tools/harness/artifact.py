"""Emit a session's artifacts as one persistable, provenance-tagged directory.

The harness is a template: a session runs on top of it and produces state
(lab_record/, deliverables, run registries) that should not be committed to
the template. This writes that state into a single artifact directory next to
the implementation repo named by solve.json `output.target-repo`, with a
provenance.json that records exactly what produced it. The user decides
whether to git-commit that directory in the target repo.
"""
import csv
import json
import shutil
from pathlib import Path

from harness import HarnessError, gitutil, guard, registry, util
from harness.config import LAB_RECORD_DIR, OUTPUT_DIR

ARTIFACTS_DIR = 'harness-artifacts'
# workspace/output/artefacts/<issue or packet>/: the local session artefacts
# of `harness pr prepare`, never copied as deliverables (it would recurse).
LOCAL_ARTEFACTS_DIR = 'artefacts'

# Parts of the lab record that are ephemeral (large or reproducible) and are
# not copied into the artifact.
EPHEMERAL_GLOBS = ('runs/*/run.log', 'runs/*/runner.log',
                   'runs/*/gpu_samples.csv', 'runs/*/*.nc', 'runs/*/*.zarr',
                   'builds/*/build.log')


def artifact_root(solve):
    """The directory the artifact tree is written under."""
    return solve.output_target_repo or (solve.root / OUTPUT_DIR)


def artifact_dir(solve, session_id):
    """<target>/harness-artifacts/<task-name>/<session-id>/."""
    name = solve.name or 'task'
    return artifact_root(solve) / ARTIFACTS_DIR / name / session_id


def provenance(solve, session_id):
    """What produced the artifact, as a dict and as a JSON file."""
    source = solve.icon_source_dir
    source_state = {}
    if source and (source / 'configure').is_file():
        state = gitutil.source_state(source)
        source_state = {
            'icon_source_dir': str(source),
            'icon_git_commit': state['git_commit'],
            'icon_dirty': state['source_dirty'],
            'icon_branch': state['branch']}
    runs = registry.rows(solve.registry)
    builds = registry.rows(solve.builds_registry)
    return {
        'harness_version': util.harness_version(solve.root),
        'harness_git_commit': gitutil.head(solve.root),
        'harness_dirty': gitutil.dirty_label(solve.root),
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
    _copy_lab_record(solve, out / LAB_RECORD_DIR, include_runs)
    _copy_tree(root / OUTPUT_DIR, out / 'deliverables', skip=out)
    _copy_session_row(solve, session_id, out / 'session_stats.csv')
    denied = guard.denials(root, session_id)
    if denied:
        (out / guard.DENIALS_FILE).write_text(
            ''.join(json.dumps(d) + '\n' for d in denied))
    util.write_json(out / 'provenance.json',
                    {**provenance(solve, session_id),
                     'guard_denials': len(denied)})
    return out, {'files': sum(1 for _ in out.rglob('*') if _.is_file()),
                 'target': str(out)}


def _copy_lab_record(solve, dest, include_runs):
    src = solve.run_root
    if not src.is_dir():
        return
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(
        '__pycache__', '*.pyc', 'sessions'))
    if not include_runs:
        shutil.rmtree(dest / 'runs', ignore_errors=True)
        shutil.rmtree(dest / 'builds', ignore_errors=True)
    else:
        for pattern in EPHEMERAL_GLOBS:
            for path in dest.glob(pattern):
                path.unlink(missing_ok=True)


def _copy_session_row(solve, session_id, dest):
    from harness import session
    row = registry.find_row(solve.root / session.STATS, 'session_id', session_id)
    if not row:
        return
    with open(dest, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        writer.writeheader()
        writer.writerow(row)


def _copy_file(src, dest):
    if Path(src).is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)


def _copy_tree(src, dest, skip=None):
    """Copies the deliverables; `skip` (the artifact itself, when it lies
    under them) and the local artefacts directory stay out."""
    src = Path(src).resolve()
    skip = Path(skip).resolve() if skip is not None else None
    if not src.is_dir() or not any(src.iterdir()):
        return

    def ignore(directory, names):
        directory = Path(directory)
        return [n for n in names
                if n in ('.gitkeep', ARTIFACTS_DIR)
                or (directory == src and n == LOCAL_ARTEFACTS_DIR)
                or directory / n == skip]

    shutil.copytree(src, dest, dirs_exist_ok=True, ignore=ignore)


def _read(path):
    try:
        return Path(path).read_text().strip()
    except FileNotFoundError:
        return ''


def load_manifest(path):
    """The provenance.json of an artifact directory, or {}."""
    data = util.read_json(Path(path) / 'provenance.json', {})
    return data if isinstance(data, dict) else {}
