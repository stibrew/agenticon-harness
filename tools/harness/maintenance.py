"""The boilerplate loop: instance init, harness feedback, upgrade.

Instances are clones of the boilerplate. Feedback about the harness is
written in the instance (feedback_add) for the human to carry to the
boilerplate; newer harness versions come back with upgrade, which also
migrates solve.json. The human pushes in both directions.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from harness import HarnessError, gitutil, labrecord, registry, session
from harness import util
from harness import config
from harness.config import BASELINE_DIR, OUTPUT_DIR, Solve, TMP_DIR

FEEDBACK_DIR = Path('lab_record') / 'harness-feedback'
# The task definition `harness init` writes when a fresh template clone has
# no solve.json (the file is gitignored in the template): only what the human
# has to fill in. The task fields are what a good issue holds (what, why,
# how, done when); a task that comes from GitHub issues replaces them with a
# `github` block. Every other key has a default and is optional; README.md
# lists them.
SOLVE_TEMPLATE = {
    'name': '',
    'goal': '',
    'background': '',
    'description': '',
    'definition-of-done': [],
    'allowed-scope': {
        'write': [],
        'budget': {'sessions': None, 'gpu-hours': None},
    },
    'icon': {'source-dir': './workspace/repo/icon',
             'build-dir': './workspace/runtime/build',
             'machine': 'gcc', 'experiment': ''},
    'git': {'user-name': '', 'user-email': ''},
}
# Keys no code ever read; `init --force` drops them from an older solve.json.
RETIRED_FIELDS = ('entry-point', 'entry-url')
VERSION_FILE = 'VERSION'
KINDS = ('fix', 'addition', 'removal')
# solve.json fields that describe the task; paths and defaults are kept.
# Lab-record entries of the last task that init --force removes besides the
# registries and directories it recreates.
ISSUE_RECORDS = ('dod.md', 'dod-source.json', 'pr', 'verify', 'quality')
TASK_FIELDS = ('name', 'goal', 'background', 'description', 'hints',
               'references', 'definition-of-done')


def version(root):
    try:
        return (Path(root) / VERSION_FILE).read_text().strip()
    except FileNotFoundError:
        return ''


def slugify(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:60] or 'item'


# --- feedback, written in an instance -------------------------------------

def feedback_add(root, target, kind, title, body='', evidence=''):
    root = Path(root)
    if kind not in KINDS:
        raise HarnessError(f'kind must be one of {", ".join(KINDS)}')
    try:
        instance = Solve.load(root).name
    except HarnessError:
        instance = ''
    path = root / FEEDBACK_DIR / f'{slugify(title)}.md'
    if path.exists():
        raise HarnessError(f'{path} exists; sharpen it instead of adding '
                           'a second item')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'---\ntarget: {target}\nkind: {kind}\nversion: {version(root)}\n'
        f'instance: {instance}\nevidence: {evidence}\n'
        f'added: {util.utc_now()[:10]}\n---\n# {title}\n\n{body.strip()}\n')
    labrecord.append_log(root, 'learned', f'harness feedback: {title}',
                         f'{path.relative_to(root)} -> {target}')
    return path


# --- upgrade, run in an instance -------------------------------------------

# What the boilerplate owns in an instance. Everything else (solve.json,
# lab_record/, session_stats.csv, workspace/) belongs to the instance and an
# upgrade never touches it; tests/baseline/ is the instance's too. The same
# table is the template write guard in guard.check_write.
BOILERPLATE_PATHS = config.BOILERPLATE_PATHS
INSTANCE_KEEP = (BASELINE_DIR + '/',)
# The upstream commit an instance was last synced to, written by init and
# upgrade. It tells a file removed upstream apart from one the instance
# wrote itself (a skill gained), which an upgrade must keep.
UPSTREAM_FILE = '.upstream'


def _base_files(root, ref, owned):
    try:
        base = (root / UPSTREAM_FILE).read_text().strip()
    except FileNotFoundError:
        base = gitutil.git(root, 'merge-base', 'HEAD', ref,
                           check=False).strip()
    if not base:
        return None
    result = gitutil.run(root, 'ls-tree', '-r', '--name-only', base, '--',
                         *owned)
    if result.returncode:
        return None
    return set(result.stdout.split('\n')) - {''}


def upgrade(root, remote='upstream', branch='main', url=''):
    """Replaces the boilerplate-owned paths with the upstream version.

    One commit per upgrade, no merge: the boilerplate's own lab record
    never reaches an instance, so there is nothing to conflict with.
    """
    root = Path(root)
    remotes = gitutil.git(root, 'remote').split()
    if remote not in remotes:
        if not url:
            raise HarnessError(f'no remote {remote!r}; pass --url '
                               '<boilerplate repository> once')
        gitutil.git(root, 'remote', 'add', remote, url)
    gitutil.git(root, 'fetch', '--quiet', remote, branch)
    ref = f'{remote}/{branch}'
    before = version(root)
    upstream = set(gitutil.git(root, 'ls-tree', '-r', '--name-only', ref,
                               '--', *BOILERPLATE_PATHS).split('\n')) - {''}
    local = set(gitutil.git(root, 'ls-files', '--',
                            *BOILERPLATE_PATHS).split('\n')) - {''}

    def present(files):
        return [p for p in BOILERPLATE_PATHS
                if any(f == p or f.startswith(p + '/') for f in files)]

    owned = present(upstream | local)
    differing = set(gitutil.git(root, 'diff', '--name-only', 'HEAD', ref,
                                '--', *owned).split('\n')) - {''}
    base = _base_files(root, ref, owned)
    stale = sorted(f for f in local - upstream
                   if not f.startswith(INSTANCE_KEEP)
                   and (base is None or f in base))
    # Instance additions under owned directories (a gained skill, a
    # baseline) are not differences to act on; upstream files are.
    if not (differing & upstream) and not stale:
        return {'updated': False, 'version': before, 'pending': ''}
    dirty = gitutil.git(root, 'status', '--porcelain', '--',
                        *owned).strip()
    if dirty:
        raise HarnessError('uncommitted changes in boilerplate-owned paths; '
                           'commit them (or file them as harness feedback) '
                           'first:\n' + dirty)
    name, email = Solve.load(root).git_identity
    if not name or not email:
        raise HarnessError('the upgrade commits; set solve.json '
                           'git.user-name / git.user-email')
    pending = gitutil.git(root, 'log', '--oneline', f'HEAD..{ref}', '--',
                          *owned).strip()
    if stale:
        gitutil.git(root, 'rm', '-q', '--', *stale)
    gitutil.git(root, 'checkout', ref, '--', *present(upstream))
    (root / UPSTREAM_FILE).write_text(
        gitutil.git(root, 'rev-parse', ref).strip() + '\n')
    gitutil.git(root, 'add', '--', UPSTREAM_FILE)
    after = version(root)
    notes = migrate_solve(root / 'solve.json')
    if notes:
        gitutil.run(root, 'add', '--', 'solve.json')
        pending = '\n'.join(filter(None, [pending] + notes))
    gitutil.git(root, '-c', f'user.name={name}', '-c', f'user.email={email}',
                'commit', '-q', '--no-verify', '-m',
                f'Upgrade harness {before or "?"} -> {after or "?"}')
    labrecord.append_log(root, 'upgrade',
                         f'harness {before or "?"} -> {after or "?"}',
                         pending)
    return {'updated': True, 'before': before, 'version': after,
            'pending': pending}


def migrate_solve(path):
    """Rewrites a pre-0.12 solve.json in place; returns what changed.

    github.packets {NAME: [N]} with packet-paths, packet-source and
    output.work-branches become {NAME: {issues, paths, branch, checkout}};
    definition-of-done-source.github moves to github. A milestone or
    project source cannot be migrated: the human lists its issues.
    icon.build-dir becomes the parent of named build environments, with
    icon.env the one in use (a series' newest member, or the old dir).
    """
    path = Path(path)
    if not path.is_file():
        return []
    data = json.loads(path.read_text())
    notes = []
    legacy = data.pop('definition-of-done-source', None)
    if isinstance(legacy, dict) and legacy.get('github') and \
            not data.get('github'):
        data['github'] = legacy['github']
        notes.append('solve.json: definition-of-done-source.github -> github')
    github = data.get('github') if isinstance(data.get('github'), dict) else {}
    output = data.get('output') if isinstance(data.get('output'), dict) else {}
    paths = github.pop('packet-paths', None) or {}
    sources = github.pop('packet-source', None) or {}
    checkouts = output.pop('work-branches', None) or {}
    packets = github.get('packets') or {}
    if paths or sources or checkouts or any(
            isinstance(v, list) for v in packets.values()):
        migrated = {}
        for name, entry in packets.items():
            entry = {'issues': entry} if isinstance(entry, list) else entry
            if name in paths:
                entry.setdefault('paths', paths[name])
            if name in sources:
                entry.setdefault('branch', sources[name])
            if entry.get('branch') in checkouts:
                entry.setdefault('checkout', checkouts[entry['branch']])
            migrated[name] = entry
        github['packets'] = migrated
        notes.append('solve.json: github.packets now hold issues, paths, '
                     'branch and checkout')
    if github.get('milestone') or github.get('project'):
        notes.append('solve.json: github milestone/project sources were '
                     'removed in 0.12.0; list the issues in github.issues '
                     '(not migrated)')
    notes += _migrate_build_dir(data, path.parent)
    if notes:
        path.write_text(json.dumps(data, indent=4) + '\n')
    return notes


def _migrate_build_dir(data, root):
    icon = data.get('icon') if isinstance(data.get('icon'), dict) else {}
    build_dir = (icon.get('build-dir') or '').rstrip('/')
    if not build_dir or icon.get('env'):
        return []
    if build_dir.endswith('{series}'):
        parent = build_dir[:-len('{series}')].rstrip('/')
        found = Path(os.path.expandvars(os.path.expanduser(parent)))
        found = found if found.is_absolute() else root / found
        numbered = sorted(
            (int(p.name[len('increment_build'):]), p.name)
            for p in (found.iterdir() if found.is_dir() else ())
            if re.fullmatch(r'increment_build\d+', p.name))
        env = numbered[-1][1] if numbered else 'baseline'
    else:
        parent, _, env = build_dir.rpartition('/')
        parent = parent or '.'
    icon['build-dir'], icon['env'] = parent, env
    return [f'solve.json: icon.build-dir {build_dir} -> {parent} with '
            f'icon.env {env}']


# --- init, run in a fresh clone --------------------------------------------

def check_pixi_lock(root):
    """Warns when the committed pixi.lock is stale against pixi.toml.

    pixi.lock is a committed template file, so a fresh instance starts from a
    pinned environment. `pixi install --locked` is the staleness gate: it
    aborts (non-zero) when the lock does not match the manifest, and never
    rewrites the lock. The check is advisory only - init must not fail over a
    missing or stale lock, and it never runs plain `pixi install`, which would
    rewrite the file. Returns a warning line, or '' when there is nothing to
    say.
    """
    root = Path(root)
    if not (root / 'pixi.toml').is_file():
        return ''
    if not (root / 'pixi.lock').is_file():
        return ('pixi.lock is missing; run `pixi install` and commit the lock '
                'so a fresh clone resolves the same environment')
    pixi = shutil.which('pixi')
    if not pixi:
        # pixi's installer drops the binary in ~/.pixi/bin and only adds it to
        # the PATH of an interactive shell, so `pixi run` does not see it here.
        candidate = Path.home() / '.pixi' / 'bin' / 'pixi'
        pixi = str(candidate) if candidate.is_file() else ''
    if not pixi:
        return ''
    try:
        env = {**os.environ, 'PIXI_NO_TELEMETRY': '1'}
        result = subprocess.run([pixi, 'install', '--locked'], cwd=str(root),
                                capture_output=True, text=True, timeout=600,
                                env=env)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    if result.returncode:
        return ('pixi.lock is stale against pixi.toml (`pixi install '
                '--locked` failed); run `pixi install` and commit the updated '
                'lock before relying on the environment')
    return ''


def init(root, force=False):
    """Turns a clone of the boilerplate into a fresh instance.

    A fresh clone has none of the instance files (solve.json, lab_record/,
    session_stats.csv): they are gitignored in the template. This creates
    them, so init is the only creator and a task session never has to.

    No remote is configured here: the clone already has `origin` pointing at
    the boilerplate, which is what `harness upgrade` fetches from. If `origin`
    is later repointed at the user's own repository, upgrade takes `--url`.
    """
    root = Path(root)
    lab = root / 'lab_record'
    lab.mkdir(parents=True, exist_ok=True)
    recorded = (registry.rows(lab / 'runs.csv')
                or registry.rows(root / 'session_stats.csv'))
    if recorded and not force:
        raise HarnessError('this checkout has runs or sessions recorded; '
                           'pass --force to reset it as a new instance')
    for name, text in labrecord.TEMPLATES.items():
        (lab / name).write_text(text)
    for sub in ('runs', 'builds', 'backlog', 'harness-feedback', 'sessions'):
        directory = lab / sub
        (directory).mkdir(parents=True, exist_ok=True)
        for child in directory.iterdir():
            if child.name == '.gitkeep':
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    for name in ISSUE_RECORDS:
        path = lab / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    (lab / 'runs.csv').unlink(missing_ok=True)
    registry.ensure_header(lab / 'runs.csv', registry.RUN_COLUMNS)
    (lab / 'builds.csv').unlink(missing_ok=True)
    (root / session.STATS).write_text(session.HEADER)
    shutil.rmtree(root / '.harness', ignore_errors=True)
    solve_path = root / 'solve.json'
    if solve_path.is_file():
        blank_solve(solve_path)
    else:
        solve_path.write_text(json.dumps(SOLVE_TEMPLATE, indent=4) + '\n')
    for keep in (OUTPUT_DIR, TMP_DIR, BASELINE_DIR):
        directory = root / keep
        directory.mkdir(parents=True, exist_ok=True)
        if keep != BASELINE_DIR:
            # Deliverables and scratch belong to the last task; baselines
            # are references for the next one and stay.
            for child in directory.iterdir():
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                elif child.name != '.gitkeep':
                    child.unlink()
        (directory / '.gitkeep').touch()
    if gitutil.is_repo(root):
        head = gitutil.head(root)
        if head:
            (root / UPSTREAM_FILE).write_text(
                gitutil.git(root, 'rev-parse', 'HEAD').strip() + '\n')
    warning = check_pixi_lock(root)
    if warning:
        print(f'[agenticon] warning: {warning}')


def blank_solve(path):
    if not path.is_file():
        return
    data = json.loads(path.read_text())
    retired = [key for key in RETIRED_FIELDS if data.pop(key, None) is not None]
    for key in TASK_FIELDS:
        if isinstance(data.get(key), list):
            data[key] = []
        elif key in data:
            data[key] = ''
    scope = data.setdefault('allowed-scope', {})
    scope['write'] = []
    if scope.pop('read-only', None) is not None:  # nothing ever enforced it
        retired.append('allowed-scope.read-only')
    if retired:
        print('[agenticon] solve.json: removed retired keys '
              + ', '.join(retired))
    scope['budget'] = {k: None for k in scope.get('budget', {})} or {
        'sessions': None, 'gpu-hours': None}
    if isinstance(data.get('github'), dict):
        # The repository outlives the task; issues, packets and PR rules
        # were the last task's.
        data['github'] = {k: v for k, v in data['github'].items()
                          if k == 'repo'}
    for key in ('user-name', 'user-email'):
        data.setdefault('git', {})[key] = ''
    icon = data.setdefault('icon', {})
    icon['experiment'] = ''
    if 'branch' in icon:
        icon['branch'] = ''
    path.write_text(json.dumps(data, indent=4) + '\n')
