"""Permission policy and hook wiring, rendered into the runtime adapters.

harness-sync writes .claude/settings.json, .opencode/opencode.json,
.openhands/hooks.json, the .opencode/agents stubs and the skill symlinks
from the tables below; tests/test_adapters.py fails when they drift. Edit
this file, never the generated ones.
"""
import json
import os
import re
from pathlib import Path

from harness import HarnessError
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
    'git remote', 'git ls-files', 'git ls-tree', 'git submodule status',
    'python3', 'make', 'ls', 'cat',
    'head', 'tail', 'wc', 'grep', 'find', 'df', 'free', 'nproc',
    'nvidia-smi', 'cuobjdump', 'ldd')
# Claude Code Edit rules; '/' is the repository root, '//' the filesystem.
READ_ONLY_PATHS = ('/workspace/input/**', '//opt/**', '//usr/**',
                   '/lab_record/runs.csv', '/lab_record/builds.csv')
HOOK_EVENTS = (('SessionStart', 30), ('UserPromptSubmit', 10),
               ('PreToolUse', 10), ('Stop', 20), ('SessionEnd', 60))
TOOL_MATCHERS = {'PreToolUse': 'Bash'}
OPENHANDS_EVENTS = {'SessionStart': 'session_start',
                    'UserPromptSubmit': 'user_prompt_submit',
                    'PreToolUse': 'pre_tool_use', 'Stop': 'stop',
                    'SessionEnd': 'session_end'}
SYMLINKS = {'.claude/skills': '../skills', '.claude/agents': '../agents',
            '.agents/skills': '../skills'}
CLAUDE_HOOK = '"$CLAUDE_PROJECT_DIR/tools/bin/harness-hook"'
OPENHANDS_HOOK = '.openhands/hooks/harness-hook.sh'


def _bash_rule(command):
    return f'Bash({command})' if '*' in command else f'Bash({command} *)'


def _opencode_patterns(command):
    """opencode globs: `*` matches zero or more characters, so a bare
    command and its argument form are two patterns."""
    if command.endswith(' *'):
        base = command[:-2]
        return [base + '*'] if '*' in base else [base, base + ' *']
    if '*' in command:
        return [command if command.endswith('*') else command + '*']
    return [command, command + ' *']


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
                     + [f'Edit({p})' for p in READ_ONLY_PATHS])},
        'env': {'HARNESS_RUNTIME': 'claude-code'},
        'hooks': hooks}


def opencode_config():
    bash = {'*': 'ask'}  # later entries win in opencode: denies go last
    for command in ALLOWED_COMMANDS:
        for pattern in _opencode_patterns(command):
            bash[pattern] = 'allow'
    for command in DENIED_COMMANDS:
        for pattern in _opencode_patterns(command):
            bash[pattern] = 'deny'
    return {'$schema': 'https://opencode.ai/config.json',
            'instructions': ['AGENTS.md'], 'permission': {'bash': bash}}


def openhands_hooks():
    return {OPENHANDS_EVENTS[event]: [{'matcher': '*', 'hooks': [
        {'command': OPENHANDS_HOOK, 'timeout': timeout}]}]
        for event, timeout in HOOK_EVENTS}


def agent_description(path):
    m = re.search(r'^description:\s*(.+)$', Path(path).read_text(), re.M)
    return m.group(1).strip() if m else ''


def opencode_agent(name, description):
    return (f'---\ndescription: {json.dumps(description)}\nmode: subagent\n'
            'permission:\n  edit: deny\n  write: deny\n---\n\n'
            f'Follow `agents/{name}.md` in this repository: read it first, '
            'then apply\nits procedure, rules and output format exactly. '
            'Read-only.\n')


def _json(data):
    return json.dumps(data, indent=2) + '\n'


def rendered(root=ROOT):
    """{relative path: text} of every generated adapter file."""
    root = Path(root)
    files = {'.claude/settings.json': _json(claude_settings()),
             '.opencode/opencode.json': _json(opencode_config()),
             '.openhands/hooks.json': _json(openhands_hooks())}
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
