"""Permission policy and runtime adapters for Claude Code and opencode.

harness sync writes .claude/settings.json, .opencode/opencode.json, the
.opencode/agents stubs and the skill symlinks from the tables below;
tests/test_adapters.py fails when they drift. Edit this file, never the
generated ones.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from harness import HarnessError, guard
from harness.config import ROOT

# Hard rules 1 and 2. The hook in guard.py is the enforcement that sees
# compound commands; these rules are the runtimes' own first line.
DENIED_COMMANDS = ('sudo', 'doas', 'pkexec', 'su', 'git push',
                   'git * push *', 'mpirun', 'mpiexec')
# Commands a session may run without a prompt. Everything else asks.
ALLOWED_COMMANDS = (
    'tools/bin/*', './tools/bin/*', 'git status', 'git diff', 'git log',
    'git show', 'git branch', 'git rev-parse', 'git add', 'git commit',
    'git checkout', 'git switch', 'git stash', 'git fetch', 'git rm',
    'git remote -v', 'git remote show', 'git remote get-url',
    'git ls-files', 'git ls-tree', 'git submodule status',
    'python3', 'make', 'ls', 'cat',
    'head', 'tail', 'wc', 'grep', 'find', 'df', 'free', 'nproc',
    'nvidia-smi', 'cuobjdump', 'ldd')
# Everything a read-only subagent may run (its default is deny): the verifier
# procedure needs icon status and verify; nothing that locks or writes.
READONLY_ALLOWED_COMMANDS = (
    'rg *', 'grep *', 'find *', 'ls *', 'cat *', 'head *', 'tail *', 'wc *',
    'tree *', 'file *', 'stat *',
    'git status', 'git log *', 'git diff *', 'git show *', 'git branch *',
    'tools/bin/icon status *', 'tools/bin/icon verify *',
    './tools/bin/icon status *', './tools/bin/icon verify *',
    'tools/bin/icon compare *', './tools/bin/icon compare *',
    'tools/bin/harness session status',
    './tools/bin/harness session status',
    'tools/bin/harness security scan *',
    './tools/bin/harness security scan *')
# Compound commands defeat token allowlists; opencode has no hook to split
# them, so they are denied there.
SHELL_META_PATTERNS = ('*;*', '*&&*', '*||*', '*|*', '*$(*', '*<(*')
# Claude Code Edit rules; '/' is the repository root, '//' the filesystem.
# Evidence paths (guard.EVIDENCE_PATHS) are added below so the CLIs stay their
# only writer under both runtimes.
READ_ONLY_PATHS = ('/workspace/input/**', '//opt/**', '//usr/**') + tuple(
    '/' + p + ('**' if p.endswith('/') else '') for p in guard.EVIDENCE_PATHS)
# Credentials no session reads (guard.is_secret is the hook's fuller check).
SECRET_READ_PATHS = tuple(
    '~/' + p + '/**' for p in guard.SECRET_HOME_DIRS) + tuple(
    '~/' + p for p in guard.SECRET_HOME_FILES) + ('**/.env', '**/.env.*')
# Destructive git commands and git configuration that can hide a push; the
# guard sees the spellings these prefixes miss.
DENIED_COMMANDS += ('git reset --hard', 'git clean', 'git stash drop',
                    'git stash clear',
                    'git checkout .', 'git checkout -- .', 'git restore .',
                    'git branch -D', 'git branch -f', 'git switch -f',
                    'git checkout -f', 'git checkout -B', 'git update-ref',
                    'git config alias*', 'git -c alias*', 'git remote add',
                    'git remote set-url', 'git remote rename',
                    'git remote remove', 'tools/bin/harness upgrade',
                    './tools/bin/harness upgrade',
                    'tools/bin/harness init --force',
                    './tools/bin/harness init --force')
HOOK_EVENTS = (('SessionStart', 30), ('UserPromptSubmit', 10),
               ('PreToolUse', 10), ('PostToolUse', 10), ('Stop', 20),
               ('SessionEnd', 60))
TOOL_MATCHERS = {'PreToolUse': ('Bash|Edit|Write|MultiEdit|NotebookEdit|'
                                  'Read|Grep|Glob'),
                 'PostToolUse': 'WebFetch|WebSearch'}
SYMLINKS = {'.claude/skills': '../skills', '.claude/agents': '../agents',
            '.agents/skills': '../skills'}
CLAUDE_HOOK = '"$CLAUDE_PROJECT_DIR/tools/bin/harness" hook'

# opencode settings, each read from HARNESS_OPENCODE_<KEY> at `harness sync`
# time with the default here. Timeouts are milliseconds; an empty default
# leaves the runtime's own value. BASE_URL overrides the active provider's
# endpoint; host.docker.internal is how a container reaches the host's models.
OPENCODE = {
    'MODEL': 'sglang-curiosity/kimi-k2.7-code',
    'CRITIC_MODEL': 'google/gemini-2.5-pro',
    'BASE_URL': '',
    'TIMEOUT_MS': '300000',
    'HEADER_TIMEOUT_MS': '120000',
    'CHUNK_TIMEOUT_MS': '120000',
    'MAX_RETRIES': '',
    'SUBAGENT_STEPS': '50',
}
# Every provider is emitted, so HARNESS_OPENCODE_MODEL=provider/model selects
# any of them. The API key is an env reference, never a literal.
OPENCODE_PROVIDERS = {
    'sglang-curiosity': ('http://host.docker.internal:18080/v1',
                         'HARNESS_OPENCODE_API_KEY',
                         ('kimi-k2.7-code', 'deepseek-v4.1-flash')),
    'sglang-leonardo': ('http://host.docker.internal:18081/v1',
                        'HARNESS_OPENCODE_SGLANG_LEONARDO_API_KEY',
                        ('glm-4.7', 'qwen3.8-flash-next')),
}
TOOLS = ('read', 'glob', 'grep', 'list', 'task', 'webfetch', 'todoread',
         'todowrite', 'write', 'edit', 'bash', 'question', 'skill')
READONLY_TOOLS = {t: t in ('read', 'glob', 'grep', 'list', 'webfetch', 'bash',
                           'skill') for t in TOOLS}


def opencode_setting(key):
    return os.environ.get(f'HARNESS_OPENCODE_{key}', OPENCODE[key])


def _bash_rule(command):
    return f'Bash({command})' if '*' in command else f'Bash({command} *)'


def _opencode_patterns(command):
    """opencode globs for one command: the bare form and the argument form."""
    if command.endswith(' *'):
        return [command[:-2], command]
    if '*' in command:
        return [command if command.endswith('*') else command + '*']
    return [command, command + ' *']


def _bash_permission(allowed, denied, default):
    """opencode applies the last matching rule, so denies come last."""
    perms = {'*': default}
    for action, commands in (('allow', allowed), ('deny', denied)):
        for command in commands:
            for pattern in _opencode_patterns(command):
                perms[pattern] = action
    return perms


def _provider(name, base_url, key_env, models):
    options = {'baseURL': base_url, 'apiKey': '{env:' + key_env + '}'}
    for key, option in (('TIMEOUT_MS', 'timeout'),
                        ('HEADER_TIMEOUT_MS', 'headerTimeout'),
                        ('CHUNK_TIMEOUT_MS', 'chunkTimeout'),
                        ('MAX_RETRIES', 'maxRetries')):
        if opencode_setting(key):
            options[option] = int(opencode_setting(key))
    return {'npm': '@ai-sdk/openai-compatible', 'name': name,
            'options': options, 'models': {m: {'name': m} for m in models}}


def _opencode_providers():
    active, _, model = opencode_setting('MODEL').partition('/')
    table = dict(OPENCODE_PROVIDERS)
    default_url = OPENCODE_PROVIDERS['sglang-curiosity'][0]
    url, key_env, models = table.get(
        active, (default_url, 'HARNESS_OPENCODE_API_KEY', (model,)))
    table[active] = (opencode_setting('BASE_URL') or url, key_env, models)
    return {name: _provider(name, *row) for name, row in table.items()}


def _write_permission():
    """Safe directories allowed, evidence denied after them, the rest asks."""
    perms = {'*': 'ask'}
    perms.update({p.rstrip('/') + '/**': 'allow' for p in guard.WRITE_ALWAYS})
    perms.update({p + ('**' if p.endswith('/') else ''): 'deny'
                  for p in guard.EVIDENCE_PATHS})
    return {'edit': perms, 'write': perms}


def _readonly_agent(description, mode='subagent', temperature=0.1, **extra):
    return {'description': description, 'mode': mode,
            'temperature': temperature, 'tools': READONLY_TOOLS,
            'permission': {'bash': _bash_permission(
                READONLY_ALLOWED_COMMANDS, SHELL_META_PATTERNS, 'deny')},
            'steps': int(opencode_setting('SUBAGENT_STEPS')), **extra}


def claude_settings():
    hooks = {}
    for event, timeout in HOOK_EVENTS:
        entry = {}
        if event in TOOL_MATCHERS:
            entry['matcher'] = TOOL_MATCHERS[event]
        entry['hooks'] = [{'type': 'command', 'command': CLAUDE_HOOK,
                           'timeout': timeout}]
        hooks[event] = [entry]
    return {
        'permissions': {
            'allow': [_bash_rule(c) for c in ALLOWED_COMMANDS],
            'deny': ([_bash_rule(c) for c in DENIED_COMMANDS]
                     + [f'Edit({p})' for p in READ_ONLY_PATHS]
                     + [f'Read({p})' for p in SECRET_READ_PATHS])},
        'env': {'HARNESS_RUNTIME': 'claude-code'},
        'hooks': hooks}


def opencode_config():
    """The whole opencode config. Defining every agent here keeps a user's
    global agents from leaking into harness sessions; opencode still merges
    global instructions and providers over it."""
    return {
        '$schema': 'https://opencode.ai/config.json',
        'model': opencode_setting('MODEL'),
        'default_agent': 'build',
        'instructions': ['AGENTS.md'],
        'agent': {
            'build': {
                'description': 'Primary agent for ICON harness tasks. '
                               'Follows AGENTS.md and the lab-record workflow.',
                'mode': 'primary', 'temperature': 0.2,
                'tools': dict.fromkeys(TOOLS, True),
                'permission': {'bash': _bash_permission(
                    ALLOWED_COMMANDS, DENIED_COMMANDS + SHELL_META_PATTERNS,
                    'ask'), **_write_permission()},
                'prompt': '{file:../AGENTS.md}'},
            'explore': _readonly_agent(
                'Read-only codebase search. Returns conclusions with '
                'file:line references.'),
            'plan': _readonly_agent(
                'Read-only planner: designs plan.md tasks with the planning '
                'skill.', mode='all', temperature=0.2),
            'critic': _readonly_agent(
                'Adversarial reviewer for risky decisions and diffs: the '
                'planning stress-test and the programming-style-guide '
                'self-review.', temperature=0.7,
                model=opencode_setting('CRITIC_MODEL')),
        },
        # Singular key: this opencode build rejects `providers`.
        'provider': _opencode_providers(),
    }


def agent_description(path):
    m = re.search(r'^description:\s*(.+)$', Path(path).read_text(), re.M)
    return m.group(1).strip() if m else ''


def opencode_agent(name, description):
    """Read-only subagent stub that points opencode at agents/<name>.md.
    No model: a subagent runs on the model of the session that calls it."""
    agent = _readonly_agent(description)
    lines = ['---', f'description: {json.dumps(description)}',
             'mode: subagent', f'steps: {agent["steps"]}',
             'temperature: 0.1', 'tools:']
    lines += [f'  {k}: {str(v).lower()}' for k, v in READONLY_TOOLS.items()]
    lines += ['permission:', '  bash:']
    lines += [f'    {json.dumps(k)}: {v}'
              for k, v in agent['permission']['bash'].items()]
    lines += ['  edit: deny', '  write: deny', '---', '',
              f'Follow `agents/{name}.md` in this repository: read it first, '
              'then apply', 'its procedure, rules and output format exactly. '
              'Read-only.', '']
    return '\n'.join(lines)


def _json(data):
    return json.dumps(data, indent=2) + '\n'


def rendered(root=ROOT):
    """{relative path: text} of every generated adapter file."""
    root = Path(root)
    files = {'.claude/settings.json': _json(claude_settings()),
             '.opencode/opencode.json': _json(opencode_config())}
    for agent in sorted((root / 'agents').glob('*.md')):
        files[f'.opencode/agents/{agent.name}'] = opencode_agent(
            agent.stem, agent_description(agent))
    return files


def drift(root=ROOT):
    """Adapter files and symlinks that differ from the policy."""
    root = Path(root)
    problems = []
    for rel, text in rendered(root).items():
        path = root / rel
        if not path.is_file() or path.read_text() != text:
            problems.append(rel)
    for rel, target in SYMLINKS.items():
        path = root / rel
        if not path.is_symlink() or os.readlink(path) != target:
            problems.append(rel)
    return problems


def validate(root=ROOT):
    """Problems the runtimes would have with the adapters: invalid JSON,
    or a config the installed opencode rejects. `drift` cannot see these,
    since it compares against the same policy that produced the files."""
    root = Path(root)
    problems = []
    for rel in ('.claude/settings.json', '.opencode/opencode.json'):
        path = root / rel
        text = path.read_text() if path.is_file() else rendered(root).get(rel)
        try:
            json.loads(text or '')
        except (json.JSONDecodeError, TypeError) as e:
            problems.append(f'{rel}: invalid JSON: {e}')
    problems += _validate_opencode(root)
    return problems


def _validate_opencode(root):
    """Ask the opencode binary, if installed, to load the project config."""
    binary = shutil.which('opencode')
    path = Path(root) / '.opencode' / 'opencode.json'
    if not binary or not path.is_file():
        return []
    try:
        result = subprocess.run([binary, 'debug', 'config'], cwd=str(root),
                                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return [f'.opencode/opencode.json: could not run opencode: {e}']
    if result.returncode == 0:
        return []
    detail = (result.stderr or result.stdout).strip().splitlines()
    return ['.opencode/opencode.json: opencode rejected the config: '
            + (detail[0] if detail else f'exit {result.returncode}')]


def sync(root=ROOT):
    """Writes every adapter file and symlink; returns what changed."""
    root = Path(root)
    changed = []
    for rel, text in rendered(root).items():
        path = root / rel
        if path.is_file() and path.read_text() == text:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        changed.append(rel)
    for rel, target in SYMLINKS.items():
        path = root / rel
        if path.is_symlink() and os.readlink(path) == target:
            continue
        if path.is_dir() and not path.is_symlink():
            raise HarnessError(f'{rel} is a real directory; move it aside')
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.exists():
            path.unlink()
        path.symlink_to(target)
        changed.append(rel)
    return changed
