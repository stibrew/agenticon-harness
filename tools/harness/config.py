"""solve.json access and the paths derived from it."""
import json
import os
import re
from pathlib import Path

from harness import HarnessError, machine

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / 'tools'
BUILD_RUN_DIR = TOOLS_DIR / 'build_and_run_icon'
EXPERIMENTS_DIR = BUILD_RUN_DIR / 'experiments'
MACHINES_DIR = BUILD_RUN_DIR / 'machines'
SOLVE_FILE = 'solve.json'
# Paths the template owns: versioned in the boilerplate, replaced wholesale by
# `harness upgrade`, and off-limits to a task session (unless the human names
# the path in allowed-scope.write). `instance.py`
# imports this so the upgrade scope and the write guard cannot drift apart.
BOILERPLATE_PATHS = ('AGENTS.md', 'README.md', 'LICENSE',
                     'agenticon',
                     '.gitignore', 'pixi.toml', 'pixi.lock',
                     '.claude', '.opencode', '.agents', 'extensions',
                     'skills', 'agents', 'tools', 'tests', 'docs')
# Instance directories, relative to the repo root. One place so the guard, the
# artifact, the session context and the defaults cannot drift apart.
LAB_RECORD_DIR = 'lab_record'
OUTPUT_DIR = 'workspace/output'
TMP_DIR = 'workspace/tmp'
HINTS_DIR = 'workspace/hints'
BASELINE_DIR = 'tests/baseline'
# Build environments are named directories under icon.build-dir.
ENV_NAME = re.compile(r'[A-Za-z][\w.-]*')
DEFAULT_ENV = 'baseline'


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
    def build_root(self):
        """icon.build-dir: the parent of the named build environments, or
        None, when ICON's own <source>/experiments is the only one."""
        return self.path('icon', 'build-dir')

    @property
    def icon_env(self):
        """The default build environment: icon.env, else baseline."""
        return self.get('icon', 'env') or DEFAULT_ENV

    def env_dir(self, name=''):
        """The directory of build environment `name` (default icon.env).
        Each holds its own builds, venv and experiments; `icon build --env
        NAME` creates one."""
        root = self.build_root
        if root is None:
            if name:
                raise HarnessError('--env needs solve.json icon.build-dir')
            src = self.icon_source_dir
            return src / 'experiments' if src else None
        name = name or self.icon_env
        if not ENV_NAME.fullmatch(name):
            raise HarnessError(f'build environment {name!r}: a plain name '
                               '(letters, digits, ".", "-", "_")')
        return root / name

    def env_names(self):
        root = self.build_root
        return sorted(p.name for p in root.iterdir() if p.is_dir()) \
            if root and root.is_dir() else []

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
        return self.env_dir()

    @property
    def icon_experiment(self):
        return self.get('icon', 'experiment')

    @property
    def icon_machine(self):
        """The machine profile under tools/build_and_run_icon/machines/."""
        return self.get('icon', 'machine') or 'gcc'

    @property
    def machine_dir(self):
        path = MACHINES_DIR / self.icon_machine
        if not (path / 'profile.json').is_file():
            have = ', '.join(sorted(p.name for p in MACHINES_DIR.iterdir()))
            raise HarnessError(f'solve.json icon.machine '
                               f'{self.icon_machine!r}: no profile; have {have}')
        return path

    @property
    def machine_profile(self):
        """machines/<icon.machine>/profile.json: environment (the mkexp
        ENVIRONMENT), kinds (the builds, first is the default), gpu."""
        with open(self.machine_dir / 'profile.json') as f:
            return json.load(f)

    @property
    def icon_input_root(self):
        """Root of ICON's input pool (grids, forcing, restarts): icon.input-root,
        else $ICON_INPUT_ROOT, else DKRZ's /pool/data."""
        return (self.get('icon', 'input-root')
                or os.environ.get('ICON_INPUT_ROOT') or '/pool/data')

    @property
    def icon_component(self):
        """The component being worked on (harness.components); its loop
        timer is the run's timer_loop_s. Empty: the atmosphere if present."""
        return self.get('icon', 'component') or ''

    @property
    def replaces_fortran(self):
        """Build-record flag keys of a sub-build that replaces part of
        ICON's Fortran, e.g. "C++ externals/ocean_cpp" (solve.json
        verify.replaces-fortran)."""
        return tuple(self.get('verify', 'replaces-fortran', default=[]) or [])

    @property
    def tmp_dir(self):
        """The agent's scratch directory: `tmp` (a path; the older
        {"path": ...} form still reads), else workspace/tmp. The agent uses
        it instead of the system /tmp, which the write guard denies."""
        value = self.get('tmp')
        if isinstance(value, dict):
            value = _expand(value.get('path', ''))
        return self._resolve(value) if value else self.root / TMP_DIR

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
    def security_scan_allow(self):
        """Path globs the secret scan skips (security.scan-allow): files
        the human knows to hold look-alikes. Only the human edits it."""
        globs = self.get('security', 'scan-allow', default=[]) or []
        if not isinstance(globs, list) or not all(
                isinstance(g, str) and g for g in globs):
            raise HarnessError('solve.json security.scan-allow must be a '
                               'list of path globs')
        return tuple(globs)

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
