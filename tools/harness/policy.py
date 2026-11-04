"""Permission policy and runtime adapters for Claude Code and opencode.

harness sync writes .claude/settings.json, .opencode/opencode.json, the
.opencode/agents stubs and the skill symlinks from the tables below;
tests/test_adapters.py fails when they drift. Edit this file, never the
generated ones.
"""
import json
import os
import re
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
    'git remote', 'git ls-files', 'git ls-tree', 'git submodule status',
    'python3', 'make', 'ls', 'cat',
    'head', 'tail', 'wc', 'grep', 'find', 'df', 'free', 'nproc',
    'nvidia-smi', 'cuobjdump', 'ldd')
# Read-only commands available to subagents (explore, plan, critic, verifier,
# plan-review). The default for these agents is deny, so this list is explicit.
# It includes the harness reads whose absence would make the verifier unable to
# follow its own procedure (agents/verifier.md step 2: icon status, icon
# verify). Job-launching commands (icon build/run/experiment, harness commit)
# stay out: a read-only subagent must not take the machine lock or write.
READONLY_ALLOWED_COMMANDS = (
    'rg *', 'grep *', 'find *', 'ls *', 'cat *', 'head *', 'tail *', 'wc *',
    'tree *', 'file *', 'stat *',
    'git status', 'git log *', 'git diff *', 'git show *', 'git branch *',
    'tools/bin/icon status *', 'tools/bin/icon verify *',
    './tools/bin/icon status *', './tools/bin/icon verify *',
    'tools/bin/icon portmap check *', './tools/bin/icon portmap check *',
    'tools/bin/icon compare *', './tools/bin/icon compare *',
    'tools/bin/harness session status',
    './tools/bin/harness session status')
# Shell metacharacters that defeat token-based allowlists. Denied in opencode
# bash permissions because opencode has no PreToolUse hook to catch compound
# commands the way Claude Code does.
SHELL_META_PATTERNS = ('*;*', '*&&*', '*||*', '*|*', '*$(*', '*<(*')
# Claude Code Edit rules; '/' is the repository root, '//' the filesystem.
# Evidence paths (guard.EVIDENCE_PATHS) are added below so the CLIs stay their
# only writer under both runtimes.
READ_ONLY_PATHS = ('/workspace/input/**', '//opt/**', '//usr/**') + tuple(
    '/' + p + ('**' if p.endswith('/') else '') for p in guard.EVIDENCE_PATHS)
HOOK_EVENTS = (('SessionStart', 30), ('UserPromptSubmit', 10),
               ('PreToolUse', 10), ('Stop', 20), ('SessionEnd', 60))
# PreToolUse covers Bash (the command policy) and the file-writing tools (the
# allowed-scope.write check, drift fix R8).
TOOL_MATCHERS = {'PreToolUse': 'Bash|Edit|Write|MultiEdit|NotebookEdit'}
SYMLINKS = {'.claude/skills': '../skills', '.claude/agents': '../agents',
            '.agents/skills': '../skills'}
CLAUDE_HOOK = '"$CLAUDE_PROJECT_DIR/tools/bin/harness" hook'

# Fluid opencode configuration. Set these before `harness sync` to switch
# models/endpoints per session without editing the generated adapters.
OPENCODE_MODEL_ENV = 'HARNESS_OPENCODE_MODEL'
OPENCODE_CRITIC_MODEL_ENV = 'HARNESS_OPENCODE_CRITIC_MODEL'
OPENCODE_BASE_URL_ENV = 'HARNESS_OPENCODE_BASE_URL'
OPENCODE_API_KEY_ENV = 'HARNESS_OPENCODE_API_KEY'
# Request bounds. A served model that hangs or streams nothing forever is a
# known failure here; these make the runtime give up instead of wedging the
# session. All optional: an env var left unset keeps the runtime's own
# default. Values are milliseconds for the timeouts, a count for retries.
OPENCODE_TIMEOUT_ENV = 'HARNESS_OPENCODE_TIMEOUT_MS'
OPENCODE_HEADER_TIMEOUT_ENV = 'HARNESS_OPENCODE_HEADER_TIMEOUT_MS'
OPENCODE_CHUNK_TIMEOUT_ENV = 'HARNESS_OPENCODE_CHUNK_TIMEOUT_MS'
OPENCODE_MAX_RETRIES_ENV = 'HARNESS_OPENCODE_MAX_RETRIES'
OPENCODE_SUBAGENT_STEPS_ENV = 'HARNESS_OPENCODE_SUBAGENT_STEPS'
DEFAULT_OPENCODE_MODEL = 'sglang-curiosity/kimi-k2.7-code'
DEFAULT_OPENCODE_CRITIC_MODEL = 'google/gemini-2.5-pro'
# The endpoint the served models actually listen on from this container. The
# 0.0.0.0 form never resolved here; the working value is the host gateway.
# Override with HARNESS_OPENCODE_BASE_URL. A wrong value makes every opencode
# session stall on connect with no output.
DEFAULT_OPENCODE_BASE_URL = 'http://host.docker.internal:18080/v1'
# Known providers, their default endpoints and the models they serve. Every
# provider listed here is emitted in the generated opencode config so it can
# be selected with HARNESS_OPENCODE_MODEL=provider-id/model-id. The active
# provider's base URL can still be overridden with HARNESS_OPENCODE_BASE_URL.
DEFAULT_OPENCODE_PROVIDERS = {
    'sglang-curiosity': {
        'base_url': 'http://host.docker.internal:18080/v1',
        'api_key_env': 'HARNESS_OPENCODE_API_KEY',
        'models': ('kimi-k2.7-code', 'deepseek-v4.1-flash'),
    },
    'sglang-leonardo': {
        'base_url': 'http://host.docker.internal:18081/v1',
        'api_key_env': 'HARNESS_OPENCODE_SGLANG_LEONARDO_API_KEY',
        'models': ('glm-4.7', 'qwen3.8-flash-next'),
    },
}
# Conservative bounds: a whole request, the time to first byte, and the gap
# between streamed chunks. 300/120/120 s give a slow-but-alive endpoint room
# while still failing a truly hung one. Subagent steps cap how many model
# turns a read-only subagent may take, so a retry storm cannot loop forever.
DEFAULT_OPENCODE_TIMEOUT_MS = '300000'
DEFAULT_OPENCODE_HEADER_TIMEOUT_MS = '120000'
DEFAULT_OPENCODE_CHUNK_TIMEOUT_MS = '120000'
DEFAULT_OPENCODE_SUBAGENT_STEPS = '50'

# Tool sets shared by agent definitions.
PRIMARY_TOOLS = {
    'read': True, 'glob': True, 'grep': True, 'list': True,
    'task': True, 'webfetch': True, 'todoread': True,
    'todowrite': True, 'write': True, 'edit': True,
    'bash': True, 'question': True, 'skill': True,
}
READONLY_TOOLS = {
    'read': True, 'glob': True, 'grep': True, 'list': True,
    'task': False, 'webfetch': True, 'todoread': False,
    'todowrite': False, 'write': False, 'edit': False,
    'bash': True, 'question': False, 'skill': True,
}


def _bash_rule(command):
    return f'Bash({command})' if '*' in command else f'Bash({command} *)'


def _opencode_patterns(command):
    """opencode globs: `*` matches zero or more characters, so a bare
    command and its argument form are two patterns.

    A command ending in ` *` yields both the bare command and the with-args
    form, whichever wildcard the base already carries (e.g. `git * push` and
    `git * push *`) rather than collapsing them into one glob.
    """
    if command.endswith(' *'):
        base = command[:-2]
        return [base, base + ' *']
    if '*' in command:
        return [command if command.endswith('*') else command + '*']
    return [command, command + ' *']


def _bash_permission_dict(allowed, denied=(), default_action='ask'):
    """Build an opencode bash permission object.

    Order: default first, then explicit allows, then explicit denies. Later
    rules override earlier ones in opencode's deprecated object format, so
    denies are emitted last and win over the default and allows.
    """
    perms = {'*': default_action}
    for command in allowed:
        for pattern in _opencode_patterns(command):
            perms[pattern] = 'allow'
    for command in denied:
        for pattern in _opencode_patterns(command):
            perms[pattern] = 'deny'
    return perms


def _opencode_model(env_var, default):
    """Model string from env or default."""
    return os.environ.get(env_var, default)


def _opencode_provider_options(base_url=None, api_key_env=None):
    """Provider options from env, with defaults for the request bounds.

    Args:
        base_url: Explicit base URL; if None, falls back to
            HARNESS_OPENCODE_BASE_URL and then DEFAULT_OPENCODE_BASE_URL.
        api_key_env: Name of the environment variable that holds the API key
            for this provider. If None, falls back to
            HARNESS_OPENCODE_API_KEY.

    The API key is never written as a secret. opencode resolves `{env:VAR}` at
    load time, so the key stays in the environment and out of the tracked
    adapter file.
    """
    if base_url is None:
        base_url = os.environ.get(OPENCODE_BASE_URL_ENV, DEFAULT_OPENCODE_BASE_URL)
    if api_key_env is None:
        api_key_env = OPENCODE_API_KEY_ENV
    options = {'baseURL': base_url}
    # Always reference the env var: a literal key would be committed with
    # .opencode/opencode.json. An unset var resolves to empty at runtime.
    options['apiKey'] = '{env:' + api_key_env + '}'
    for env_var, default, key in (
            (OPENCODE_TIMEOUT_ENV, DEFAULT_OPENCODE_TIMEOUT_MS, 'timeout'),
            (OPENCODE_HEADER_TIMEOUT_ENV, DEFAULT_OPENCODE_HEADER_TIMEOUT_MS,
             'headerTimeout'),
            (OPENCODE_CHUNK_TIMEOUT_ENV, DEFAULT_OPENCODE_CHUNK_TIMEOUT_MS,
             'chunkTimeout')):
        if os.environ.get(env_var, default):
            options[key] = int(os.environ.get(env_var, default))
    max_retries = os.environ.get(OPENCODE_MAX_RETRIES_ENV, '')
    if max_retries:
        options['maxRetries'] = int(max_retries)
    return options


def _opencode_providers():
    """Custom provider definitions derived from HARNESS_OPENCODE_MODEL.

    The active provider id is the part before the slash in the model string;
    the model id is the part after. Every known provider from
    DEFAULT_OPENCODE_PROVIDERS is emitted so it can be selected by setting
    HARNESS_OPENCODE_MODEL to provider-id/model-id. The active provider's
    baseURL, apiKey and request bounds (timeout, headerTimeout, chunkTimeout,
    maxRetries) come from the HARNESS_OPENCODE_* env vars.
    """
    active_model = _opencode_model(OPENCODE_MODEL_ENV, DEFAULT_OPENCODE_MODEL)
    active_provider_id, _, active_model_id = active_model.partition('/')
    override_base_url = os.environ.get(OPENCODE_BASE_URL_ENV)

    providers = {}
    for provider_id, info in DEFAULT_OPENCODE_PROVIDERS.items():
        base_url = info['base_url']
        if provider_id == active_provider_id and override_base_url:
            base_url = override_base_url
        providers[provider_id] = {
            'npm': '@ai-sdk/openai-compatible',
            'name': provider_id,
            'options': _opencode_provider_options(
                base_url, info.get('api_key_env')),
            'models': {m: {'name': m} for m in info['models']}
        }

    if active_provider_id not in providers:
        base_url = override_base_url or DEFAULT_OPENCODE_BASE_URL
        providers[active_provider_id] = {
            'npm': '@ai-sdk/openai-compatible',
            'name': active_provider_id,
            'options': _opencode_provider_options(base_url),
            'models': {active_model_id: {'name': active_model_id}}
        }

    return providers


def _agent_dict(description, mode, temperature, tools, permission,
                model=None, prompt=None, steps=None):
    """Agent definition for the opencode `agents` block."""
    agent = {
        'description': description,
        'mode': mode,
        'temperature': temperature,
        'tools': tools,
        'permission': permission,
    }
    if model is not None:
        agent['model'] = model
    if prompt is not None:
        agent['prompt'] = prompt
    if steps is not None:
        agent['steps'] = steps
    return agent


def _subagent_steps():
    """Model turns a read-only subagent may take before it is stopped."""
    return int(os.environ.get(OPENCODE_SUBAGENT_STEPS_ENV,
                              DEFAULT_OPENCODE_SUBAGENT_STEPS))


def _build_agent():
    """Primary agent: follows AGENTS.md and the full harness workflow."""
    return _agent_dict(
        description='Primary agent for ICON harness tasks. Follows AGENTS.md '
                    'and the lab-record workflow.',
        mode='primary',
        temperature=0.2,
        tools=PRIMARY_TOOLS,
        permission={'bash': _bash_permission_dict(
            ALLOWED_COMMANDS, DENIED_COMMANDS + SHELL_META_PATTERNS, 'ask'),
            **_write_permission()},
        prompt='{file:../AGENTS.md}')


# Paths an agent may always write, as opencode globs (drift fix R8). The
# precise allowed-scope.write check runs in the Claude Code PreToolUse hook;
# opencode has no hooks, so here the default is 'ask' and only these safe
# directories are pre-approved. Derived from guard.WRITE_ALWAYS so the two
# lists cannot drift apart.
WRITE_ALWAYS_GLOBS = tuple(p.rstrip('/') + '/**' for p in guard.WRITE_ALWAYS)


# Evidence is denied after the allow globs: opencode applies the last matching
# rule, so lab_record/runs/** is denied although lab_record/** is allowed.
EVIDENCE_GLOBS = tuple(p + ('**' if p.endswith('/') else '')
                       for p in guard.EVIDENCE_PATHS)


def _write_permission():
    perms = {'*': 'ask'}
    for glob in WRITE_ALWAYS_GLOBS:
        perms[glob] = 'allow'
    for glob in EVIDENCE_GLOBS:
        perms[glob] = 'deny'
    return {'edit': perms, 'write': perms}


def _explore_agent():
    """Read-only search subagent."""
    return _agent_dict(
        description='Read-only codebase search agent. Use the explore skill. '
                    'Returns conclusions with file:line references.',
        mode='subagent',
        temperature=0.1,
        tools=READONLY_TOOLS,
        permission={'bash': _bash_permission_dict(
            READONLY_ALLOWED_COMMANDS, SHELL_META_PATTERNS, 'deny')},
        steps=_subagent_steps())


def _plan_agent():
    """Read-only planning subagent."""
    return _agent_dict(
        description='Read-only software architect. Use the writing-plans '
                    'skill. Designs implementation plans for complex tasks.',
        mode='all',
        temperature=0.2,
        tools=READONLY_TOOLS,
        permission={'bash': _bash_permission_dict(
            READONLY_ALLOWED_COMMANDS, SHELL_META_PATTERNS, 'deny')},
        steps=_subagent_steps())


def _critic_agent():
    """Adversarial reviewer subagent."""
    return _agent_dict(
        description='Adversarial reviewer for risky or hard-to-reverse '
                    'decisions. Use the critic skill.',
        mode='subagent',
        temperature=0.7,
        tools=READONLY_TOOLS,
        permission={'bash': _bash_permission_dict(
            READONLY_ALLOWED_COMMANDS, SHELL_META_PATTERNS, 'deny')},
        model=_opencode_model(OPENCODE_CRITIC_MODEL_ENV,
                              DEFAULT_OPENCODE_CRITIC_MODEL),
        steps=_subagent_steps())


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
    """Complete opencode config: model, agents, and providers.

    Defining the full agent block locally prevents the global user config
    from leaking its own build/explore/plan/critic agents into harness
    sessions. Provider endpoints are read from env vars so they stay fluid.

    Note: opencode merges project config over the global user config rather
    than replacing it. Any global agents not redefined here, plus global
    instructions/providers, still appear in the resolved config. True
    isolation requires removing or renaming ~/.config/opencode/opencode.jsonc.
    """
    return {
        '$schema': 'https://opencode.ai/config.json',
        'model': _opencode_model(OPENCODE_MODEL_ENV, DEFAULT_OPENCODE_MODEL),
        'default_agent': 'build',
        'instructions': ['AGENTS.md'],
        'agent': {
            'build': _build_agent(),
            'explore': _explore_agent(),
            'plan': _plan_agent(),
            'critic': _critic_agent(),
        },
        # The key is singular: this opencode build rejects `providers`
        # ("Unrecognized key"), which silently breaks every harness session
        # started with the generated adapter. A hand edit in one instance had
        # the fix and `harness sync` reverted it; this is the durable fix.
        'provider': _opencode_providers(),
    }


def agent_description(path):
    m = re.search(r'^description:\s*(.+)$', Path(path).read_text(), re.M)
    return m.group(1).strip() if m else ''


def _yaml_scalar(value):
    """Format a value for YAML frontmatter."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, str):
        return json.dumps(value)
    return str(value)


def _yaml_bash_permissions(allowed, denied=(), default_action='deny'):
    """YAML block for an agent's bash permission mapping."""
    lines = [f'    "*": {default_action}']
    for command in allowed:
        for pattern in _opencode_patterns(command):
            lines.append(f'    {json.dumps(pattern)}: allow')
    for command in denied:
        for pattern in _opencode_patterns(command):
            lines.append(f'    {json.dumps(pattern)}: deny')
    return '\n'.join(lines)


def _yaml_tools(tools):
    """YAML block for an agent's tools mapping."""
    lines = ['tools:']
    for name, value in tools.items():
        lines.append(f'  {name}: {_yaml_scalar(value)}')
    return '\n'.join(lines) + '\n'


def opencode_agent(name, description):
    """Stub agent file for agents defined under agents/*.md.

    verifier and plan-review are read-only subagents: they get a restricted
    tool set, explicit bash permissions, edit/write denied, and a step limit so
    a stalled endpoint cannot turn them into an unbounded loop.
    """
    model = _opencode_model(OPENCODE_MODEL_ENV, DEFAULT_OPENCODE_MODEL)
    return (
        '---\n'
        f'description: {json.dumps(description)}\n'
        'mode: subagent\n'
        f'model: {json.dumps(model)}\n'
        f'steps: {_subagent_steps()}\n'
        'temperature: 0.1\n'
        f'{_yaml_tools(READONLY_TOOLS)}'
        'permission:\n'
        '  bash:\n'
        f'{_yaml_bash_permissions(READONLY_ALLOWED_COMMANDS, SHELL_META_PATTERNS, "deny")}\n'
        '  edit: deny\n'
        '  write: deny\n'
        '---\n\n'
        f'Follow `agents/{name}.md` in this repository: read it first, '
        'then apply\nits procedure, rules and output format exactly. '
        'Read-only.\n')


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
    """Runtime problems the rendered adapters have, as a list of reasons.

    `drift` only says the file matches policy.py, which is the same source
    that produced it: a policy bug passes `drift` and still breaks every
    session (drift fix D11). This asks the runtime itself, so an invalid
    adapter is caught before an agent starts.

    Checks the real generated file when present, else the rendered text:
    JSON must parse, and opencode (when installed) must accept the config.
    """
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
    """Ask the opencode binary to load the project config, if it is installed."""
    import shutil
    import subprocess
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
