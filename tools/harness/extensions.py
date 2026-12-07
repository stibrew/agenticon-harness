"""Extensions: optional parts of the harness a task turns on in solve.json.

  "extensions": ["port"]

Each extension is a directory extensions/<name>/ at the repository root:

  README.md     what it adds and the solve.json keys it reads
  skills/       skills, linked into skills/ while the extension is enabled
  commands.py   optional; COMMANDS = {'icon': {...}, 'harness': {...}} adds
                subcommands to the two CLIs

Nothing has to be run by hand: the CLIs read solve.json on every call, and
`harness session start` (the Claude Code SessionStart hook) links the skills
of the enabled extensions into skills/ and removes those of the others. The
links are local: they go into .git/info/exclude, never into a commit.
"""
import importlib
import os
import sys
from pathlib import Path

from harness import HarnessError
from harness.config import ROOT, Solve

DIR = 'extensions'
SKILLS = 'skills'


def available(root=ROOT):
    base = Path(root) / DIR
    return sorted(p.name for p in base.iterdir()
                  if p.is_dir() and (p / 'README.md').is_file()) \
        if base.is_dir() else []


def enabled(root=ROOT):
    """The extensions solve.json names; raises on one that does not exist.
    Without a readable solve.json, none."""
    try:
        names = Solve.load(root).get('extensions', default=[]) or []
    except HarnessError:
        return []
    if isinstance(names, str) or not all(isinstance(n, str) for n in names):
        raise HarnessError('solve.json extensions: a list of names')
    have = available(root)
    for name in names:
        if name not in have:
            raise HarnessError(f'solve.json extensions: no extension '
                               f'{name!r}; have {", ".join(have) or "none"}')
    return list(names)


def commands(root, group):
    """{name: function} the enabled extensions add to `group` (icon or
    harness). A broken solve.json adds none, so the CLI still starts."""
    try:
        names = enabled(root)
    except HarnessError:
        return {}
    root_dir = str(Path(root).resolve())
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    found = {}
    for name in names:
        if not (Path(root) / DIR / name / 'commands.py').is_file():
            continue
        module = importlib.import_module(f'{DIR}.{name}.commands')
        found.update(getattr(module, 'COMMANDS', {}).get(group, {}))
    return found


def skill_dirs(root, name):
    base = Path(root) / DIR / name / SKILLS
    return sorted(p for p in base.iterdir() if (p / 'SKILL.md').is_file()) \
        if base.is_dir() else []


def link_skills(root=ROOT):
    """Makes skills/ hold a link to every skill of an enabled extension and
    no link to one of a disabled extension. Returns the linked names."""
    root = Path(root)
    skills = root / SKILLS
    wanted = {d.name: d for name in enabled(root) for d in skill_dirs(root, name)}
    ext_root = (root / DIR).resolve()
    for link in skills.iterdir():
        if link.is_symlink() and link.name not in wanted:
            target = Path(os.path.realpath(link))
            if ext_root in target.parents:
                link.unlink()
    for name, source in wanted.items():
        link = skills / name
        target = os.path.relpath(source, skills)
        if link.is_symlink() and os.readlink(link) == target:
            continue
        if link.exists() and not link.is_symlink():
            raise HarnessError(f'{link} exists and is not an extension link; '
                               f'two skills are named {name!r}')
        if link.is_symlink():
            link.unlink()
        link.symlink_to(target)
    _exclude(root, [f'/{SKILLS}/{name}' for name in wanted])
    return sorted(wanted)


def _exclude(root, patterns):
    """Keeps the links out of `git status` without touching .gitignore."""
    info = root / '.git' / 'info'
    if not info.is_dir() or not patterns:
        return
    path = info / 'exclude'
    have = path.read_text().splitlines() if path.is_file() else []
    new = [p for p in patterns if p not in have]
    if new:
        with open(path, 'a') as f:
            f.write(''.join(f'{p}\n' for p in new))
