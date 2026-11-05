"""The boilerplate loop: instance init, harness feedback, harvest, upgrade.

Instances are clones of the boilerplate. Feedback about the harness is
written in the instance (feedback_add), collected into the boilerplate
(harvest), applied there by a session using the harvest skill, and pulled
back into instances (upgrade). The human pushes in both directions.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from harness import HarnessError, gitutil, labrecord, registry, stats, util
from harness import config
from harness.config import (BASELINE_DIR, OUTPUT_DIR, Solve, TMP_DIR,
                            state_dir)

FEEDBACK_DIR = Path('lab_record') / 'harness-feedback'
HARVEST_DIR = Path('lab_record') / 'harvest'
# A blank task definition `harness init` writes when a fresh template clone has
# no solve.json (the file is gitignored in the template).
SOLVE_TEMPLATE = {
    'entry-point': 'manual',
    'entry-url': '',
    'name': '',
    'goal': '',
    'background': '',
    'description': '',
    'hints': '',
    'references': [],
    'definition-of-done': [],
    'allowed-scope': {
        'write': [],
        'read-only': [],
        'budget': {'sessions': None, 'gpu-hours': None},
    },
    'output': {'target-repo': ''},
    'icon': {'source-dir': './workspace/repo/icon',
             'build-dir': './workspace/runtime/build/{series}',
             'branch': '', 'experiment': ''},
    'git': {'user-name': '', 'user-email': ''},
    'tmp': {'path': './workspace/tmp', 'persist': 'no'},
    'run': {'path': './lab_record/'},
}
VERSION_FILE = 'VERSION'
KINDS = ('fix', 'addition', 'removal')
# solve.json fields that describe the task; paths and defaults are kept.
# Lab-record entries of the last task that init --force removes besides the
# registries and directories it recreates.
ISSUE_RECORDS = ('dod.md', 'dod-source.json', 'pr', 'verify', 'quality')
TASK_FIELDS = ('entry-url', 'name', 'goal', 'background', 'description',
               'hints', 'references', 'definition-of-done')
_TASK_HEADING = re.compile(r'^### Task (\d+):', re.M)
_FRONTMATTER = re.compile(r'^---\n(.*?)\n---\n?(.*)$', re.S)
_TITLE = re.compile(r'^#\s+(.+)$', re.M)


def version(root):
    try:
        return (Path(root) / VERSION_FILE).read_text().strip()
    except FileNotFoundError:
        return ''


def slugify(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:60] or 'item'


def parse_frontmatter(text):
    m = _FRONTMATTER.match(text)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        if ':' in line:
            key, value = line.split(':', 1)
            meta[key.strip()] = value.strip()
    return meta, m.group(2)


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


def feedback_list(root):
    return sorted((Path(root) / FEEDBACK_DIR).glob('*.md'))


# --- harvest, run in the boilerplate ---------------------------------------

def materialize(root, source):
    """A local instance path as is; a git URL as a fresh shallow clone."""
    path = Path(source).expanduser()
    if path.is_dir():
        return path.resolve()
    if '://' in source or source.endswith('.git') or ':' in source:
        dest = state_dir(root) / 'harvest' / 'clones' / slugify(source)
        shutil.rmtree(dest, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        gitutil.git(dest.parent, 'clone', '--quiet', '--depth', '1',
                    source, str(dest))
        return dest
    raise HarnessError(f'{source}: not a directory and not a git URL')


def feedback_items(instance, source):
    items = []
    for path in sorted((instance / FEEDBACK_DIR).glob('*.md')):
        meta, body = parse_frontmatter(path.read_text())
        title = _TITLE.search(body)
        items.append({'target': meta.get('target', '?'),
                      'kind': meta.get('kind', 'fix'),
                      'title': title.group(1).strip() if title else path.stem,
                      'slug': path.stem, 'source': source, 'file': str(path),
                      'version': meta.get('version', ''),
                      'evidence': meta.get('evidence', '')})
    return items


def skill_items(root, instance, source, staging):
    """Skills an instance added or changed relative to the boilerplate."""
    items = []
    for skill_md in sorted((instance / 'skills').glob('*/SKILL.md')):
        name = skill_md.parent.name
        ours = Path(root) / 'skills' / name / 'SKILL.md'
        if ours.is_file() and ours.read_text() == skill_md.read_text():
            continue
        staged = staging / 'skills' / name
        shutil.rmtree(staged, ignore_errors=True)
        shutil.copytree(skill_md.parent, staged)
        items.append({'target': f'skills/{name}',
                      'kind': 'fix' if ours.is_file() else 'addition',
                      'title': f"{'changed' if ours.is_file() else 'new'} "
                               f'skill {name}',
                      'slug': f'skill-{name}', 'source': source,
                      'file': str(skill_md), 'staged': str(staged)})
    return items


def hook_error_items(instance, source):
    path = instance / '.harness' / 'hook-errors.log'
    if not path.is_file() or not path.read_text().strip():
        return []
    return [{'target': 'tools/harness/hooks.py', 'kind': 'fix',
             'title': f'hook errors in {source}', 'slug': 'hook-errors',
             'source': source, 'file': str(path)}]


def harvest(root, sources):
    """Collects feedback from instances into plan.md tasks and a record."""
    root = Path(root)
    stamp = util.stamp()
    staging = state_dir(root) / 'harvest' / stamp
    items = []
    for source in sources:
        instance = materialize(root, source)
        items += feedback_items(instance, source)
        items += skill_items(root, instance, source, staging)
        items += hook_error_items(instance, source)
    seen, unique = set(), []
    for item in items:
        key = (item['target'], item['slug'])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    if not unique:
        return [], None
    record = root / HARVEST_DIR / stamp
    record.mkdir(parents=True, exist_ok=True)
    for item in unique:
        if item.get('file'):
            dst = record / f"{item['slug']}{Path(item['file']).suffix or '.txt'}"
            shutil.copy2(item['file'], dst)
            item['record'] = str(dst.relative_to(root))
    util.write_json(record / 'items.json', unique)
    append_tasks(root, unique, stamp)
    labrecord.append_log(
        root, 'learned', f'harvest {stamp}: {len(unique)} item(s)',
        '\n'.join(f"- {i['target']}: {i['title']} ({i['source']})"
                  for i in unique))
    return unique, record


def append_tasks(root, items, stamp):
    path = Path(root) / 'lab_record' / 'plan.md'
    text = path.read_text() if path.is_file() else '# Plan\n'
    numbers = [int(n) for n in _TASK_HEADING.findall(text)]
    n = max(numbers, default=0) + 1
    blocks = []
    for item in items:
        where = item.get('record') or item.get('staged') or item.get('file')
        blocks.append(
            f"### Task {n}: [harvest {stamp}] {item['title']}\n"
            f"Target: {item['target']} ({item['kind']}); source: "
            f"{item['source']}; copy: {where}\n"
            f"- [ ] review the copy against the current {item['target']}\n"
            '- [ ] apply it, or decide against it with a [decision] entry in '
            'log.md\n'
            '- [ ] tools/bin/harness sync && python3 -m unittest discover -s '
            'tests -t .\n'
            '- [ ] log.md [learned] entry naming the instance and the '
            'evidence\n')
        n += 1
    blocks.append(
        f'### Task {n}: [harvest {stamp}] release\n'
        '- [ ] bump VERSION and note the changes in log.md\n'
        '- [ ] tools/bin/harness commit -m "Harvest <date>" <paths>\n'
        '- [ ] tools/bin/harness session needs-human "git push" "release"\n')
    path.write_text(text.rstrip('\n') + '\n\n' + '\n'.join(blocks))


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
    gitutil.git(root, '-c', f'user.name={name}', '-c', f'user.email={email}',
                'commit', '-q', '--no-verify', '-m',
                f'Upgrade harness {before or "?"} -> {after or "?"}')
    labrecord.append_log(root, 'upgrade',
                         f'harness {before or "?"} -> {after or "?"}',
                         pending)
    return {'updated': True, 'before': before, 'version': after,
            'pending': pending}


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
    for sub in ('runs', 'builds', 'backlog', 'harness-feedback', 'harvest',
                'sessions'):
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
    (root / stats.STATS).write_text(stats.HEADER)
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
    for key in TASK_FIELDS:
        if isinstance(data.get(key), list):
            data[key] = []
        elif key in data:
            data[key] = ''
    scope = data.setdefault('allowed-scope', {})
    scope['write'], scope['read-only'] = [], []
    scope['budget'] = {k: None for k in scope.get('budget', {})} or {
        'sessions': None, 'gpu-hours': None}
    if isinstance(data.get('github'), dict):
        # The repository outlives the task; issues, milestone, board and PR
        # rules were the last task's.
        data['github'] = {k: v for k, v in data['github'].items()
                          if k == 'repo'}
    output = data.setdefault('output', {})
    if isinstance(output, dict):
        output.setdefault('target-repo', '')
    for key in ('user-name', 'user-email'):
        data.setdefault('git', {})[key] = ''
    for key in ('branch', 'experiment'):
        data.setdefault('icon', {})[key] = ''
    path.write_text(json.dumps(data, indent=4) + '\n')
