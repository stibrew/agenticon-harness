"""solve.json access and the paths derived from it."""
import json
import os
import re
from pathlib import Path

from harness import HarnessError, machine

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / 'tools'
GB10_DIR = TOOLS_DIR / 'build_and_run_icon' / 'gb10-hybrid'
SOLVE_FILE = 'solve.json'
# Paths the template owns: versioned in the boilerplate, replaced wholesale by
# `harness upgrade`, and off-limits to a task session (a template fix goes
# through `harness feedback add` or a maintenance session). `maintenance.py`
# imports this so the upgrade scope and the write guard cannot drift apart.
BOILERPLATE_PATHS = ('AGENTS.md', 'README.md', 'LICENSE', 'VERSION',
                     '.gitignore', 'pixi.toml', 'pixi.lock',
                     '.claude', '.opencode', '.agents',
                     'skills', 'agents', 'tools', 'tests')
# Env var that marks a session as harness maintenance: the template write
# guard stands down so the session may edit the template.
MAINTENANCE_ENV = 'HARNESS_MAINTENANCE'
# Instance directories, relative to the repo root. One place so the guard, the
# artifact, the session context and the defaults cannot drift apart.
LAB_RECORD_DIR = 'lab_record'
OUTPUT_DIR = 'workspace/output'
TMP_DIR = 'workspace/tmp'
BASELINE_DIR = 'tests/baseline'
# icon.build-dir may end in this token: one build directory per iteration,
# named baseline, increment_build1, increment_build2, ...
SERIES_TOKEN = '{series}'
SERIES_FIRST = 'baseline'
SERIES_PREFIX = 'increment_build'


def series_members(parent):
    """Existing build directories of a series, baseline first, then by N."""
    parent = Path(parent)
    if not parent.is_dir():
        return []
    members = [parent / SERIES_FIRST] if (parent / SERIES_FIRST).is_dir() \
        else []
    numbered = []
    for child in parent.iterdir():
        if child.is_dir() and child.name.startswith(SERIES_PREFIX):
            try:
                numbered.append((int(child.name[len(SERIES_PREFIX):]), child))
            except ValueError:
                continue
    return members + [child for _, child in sorted(numbered)]


def state_dir(root=None):
    """Runtime state (locks, session markers); gitignored."""
    path = Path(root or ROOT) / '.harness'
    path.mkdir(exist_ok=True)
    return path


def _expand(value):
    if isinstance(value, str) and value:
        return os.path.expandvars(os.path.expanduser(value))
    return value


class Solve:
    """The task description in solve.json plus derived paths."""

    def __init__(self, data, root=ROOT):
        self.data = data
        self.root = Path(root)

    @classmethod
    def load(cls, root=ROOT):
        path = Path(root) / SOLVE_FILE
        try:
            with open(path) as f:
                return cls(json.load(f), root)
        except FileNotFoundError:
            raise HarnessError(f'{path} not found')
        except json.JSONDecodeError as e:
            raise HarnessError(f'{path}: invalid JSON: {e}')

    def get(self, *keys, default=''):
        node = self.data
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return _expand(node)

    def path(self, *keys):
        """A path value, relative ones resolved against the repo root."""
        value = self.get(*keys)
        return self._resolve(value) if value else None

    def _resolve(self, value):
        path = Path(value)
        return path if path.is_absolute() else (self.root / path).resolve()

    @property
    def build_series_root(self):
        """Parent of the build series, or None for a single build-dir."""
        value = self.get('icon', 'build-dir')
        if SERIES_TOKEN not in value:
            return None
        if not value.rstrip('/').endswith(SERIES_TOKEN):
            raise HarnessError(f'solve.json icon.build-dir: {SERIES_TOKEN} '
                               'must be the last path component')
        return self._resolve(value.replace(SERIES_TOKEN, '').rstrip('/'))

    def next_env_dir(self):
        """The directory a new build of the series goes to."""
        root = self.build_series_root
        if root is None:
            return self.icon_env_dir
        members = series_members(root)
        if not members:
            return root / SERIES_FIRST
        numbered = [m for m in members if m.name != SERIES_FIRST]
        return root / f'{SERIES_PREFIX}{len(numbered) + 1}'

    def member_env_dir(self, name):
        """A named build of the series (created if absent): next to the
        baseline, never the current build (series_members skips it)."""
        root = self.build_series_root
        if root is None:
            raise HarnessError('--member needs a build series: put '
                               f'{SERIES_TOKEN} at the end of icon.build-dir')
        if not re.fullmatch(r'[A-Za-z][\w.-]*', name) or name == SERIES_FIRST \
                or name.startswith(SERIES_PREFIX):
            raise HarnessError(f'--member {name!r}: a plain name, not '
                               f'{SERIES_FIRST} or {SERIES_PREFIX}N')
        path = root / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def env_dir_named(self, name):
        root = self.build_series_root
        if root is None:
            raise HarnessError('--env needs a build series: put '
                               f'{SERIES_TOKEN} at the end of icon.build-dir')
        path = root / name
        if not path.is_dir():
            names = ', '.join(m.name for m in series_members(root)) or 'none'
            raise HarnessError(f'no build {name!r} under {root}; have: '
                               f'{names}')
        return path

    @property
    def name(self):
        return self.get('name') or 'task'

    @property
    def goal(self):
        return self.get('goal')

    @property
    def icon_source_dir(self):
        return self.path('icon', 'source-dir')

    def require_icon(self):
        src = self.icon_source_dir
        if src is None:
            raise HarnessError(
                'solve.json icon.source-dir is empty; the human provides '
                'the ICON checkout (hard rule 4: never clone it)')
        if not (src / 'configure').is_file():
            raise HarnessError(f'{src} is not an ICON source tree')
        return src

    @property
    def icon_branch(self):
        """The ICON checkout's branch: icon.branch, or `name` when it is empty.

        Used as-is, with no `agent/` prefix. The harness only checks it; it
        never creates or switches branches.
        """
        return self.get('icon', 'branch') or self.name

    @property
    def icon_env_dir(self):
        """The current build directory: newest series member, the configured
        build-dir, or ICON's own <source>/experiments."""
        root = self.build_series_root
        if root is not None:
            members = series_members(root)
            return members[-1] if members else root / SERIES_FIRST
        build_dir = self.path('icon', 'build-dir')
        if build_dir:
            return build_dir
        src = self.icon_source_dir
        return src / 'experiments' if src else None

    @property
    def icon_experiment(self):
        return self.get('icon', 'experiment')

    @property
    def icon_machine(self):
        """The machine profile under tools/build_and_run_icon/machines/."""
        return self.get('icon', 'machine') or 'gb10'

    @property
    def icon_component(self):
        """The component being worked on (harness.components); its loop
        timer is the run's timer_loop_s. Empty: the atmosphere if present."""
        return self.get('icon', 'component') or ''

    @property
    def replaces_fortran(self):
        """Build-record flag keys of a sub-build that replaces part of
        ICON's Fortran, e.g. "C++ externals/ocean_cpp" (solve.json
        port.replaces-fortran)."""
        return tuple(self.get('port', 'replaces-fortran', default=[]) or [])

    @property
    def tmp_dir(self):
        return self.path('tmp', 'path') or self.root / TMP_DIR

    @property
    def tmp_persist(self):
        value = str(self.get('tmp', 'persist', default='no')).lower()
        return value in ('yes', 'true', '1')

    @property
    def run_root(self):
        return self.path('run', 'path') or self.root / LAB_RECORD_DIR

    @property
    def runs_dir(self):
        return self.run_root / 'runs'

    @property
    def registry(self):
        return self.run_root / 'runs.csv'

    @property
    def builds_dir(self):
        return self.run_root / 'builds'

    @property
    def builds_registry(self):
        return self.run_root / 'builds.csv'

    @property
    def run_gate(self):
        """solve.json run-gate over the defaults in harness.machine."""
        return {**machine.GATE_DEFAULTS, **(self.get('run-gate') or {})}

    @property
    def git_identity(self):
        return self.get('git', 'user-name'), self.get('git', 'user-email')

    @property
    def budget(self):
        return self.get('allowed-scope', 'budget', default={}) or {}

    @property
    def definition_of_done(self):
        return self.get('definition-of-done', default=[]) or []

    @property
    def verify(self):
        """solve.json verify block over the defaults in verification.runcheck."""
        from verification import runcheck  # local: keeps config import-light
        return {**runcheck.VERIFY_DEFAULTS, **(self.get('verify') or {})}

    @property
    def allowed_scope_write(self):
        """Paths the agent may change; empty means unconstrained."""
        return self.get('allowed-scope', 'write', default=[]) or []

    @property
    def output_work_branch(self):
        """The branch of output.target-repo that `harness commit --repo
        target` commits code on and `harness pr prepare` builds PRs on.

        Created by the human; the harness only checks it, like icon.branch.
        """
        return self.get('output', 'work-branch') or ''

    def work_checkout(self, branch=''):
        """(branch, checkout) for `harness commit --repo target`.

        The default is output.work-branch in output.target-repo. A packet
        (solve.json github.packets) may name its own branch and checkout,
        a git worktree of the target repo the human created, so a later
        checkpoint's code does not reach an earlier checkpoint's PR.
        """
        default = self.output_work_branch
        if not branch or branch == default:
            return default, self.output_target_repo
        packets = (self.get('github', default={}) or {}).get('packets') or {}
        for packet in packets.values():
            if isinstance(packet, dict) and packet.get('branch') == branch \
                    and packet.get('checkout'):
                return branch, self._resolve(packet['checkout'])
        raise HarnessError(f'{branch!r} is not output.work-branch nor the '
                           'branch of a github.packets entry with a checkout')

    @property
    def output_target_repo(self):
        """Where the session artifact is emitted; default workspace/output.

        A path (absolute or relative to the harness root). Point it at the
        repository where the implementation lives so the artifact lands next
        to the work it describes.
        """
        value = self.get('output', 'target-repo')
        if not value:
            return None
        return self._resolve(value)
