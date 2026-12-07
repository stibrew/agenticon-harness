"""The Claude Code PreToolUse policy: sudo and git push are human-only
(hard rule 1), builds and runs go through the CLIs (hard rule 2), writes stay
in scope and evidence is written only by the CLIs (hard rule 3). A denial is
the whole response; the agent records the request under Needs human.

Shell commands are read with harness.shell (quotes, heredocs, substitutions,
keywords) and judged one simple command at a time. The rules fail closed:
text the reader cannot split, a command word or a write target only the
shell can compute, and a hard-rule name passed to a command not known to
treat its arguments as data are all denied. What no reader can see is what
a program does once it runs; docs/security.md lists that."""
import fnmatch
import json
import os
import re
import tempfile
from pathlib import Path

from harness import shell
from harness.config import (BASELINE_DIR, BOILERPLATE_PATHS, LAB_RECORD_DIR,
                            OUTPUT_DIR, TMP_DIR)

# Text patterns for a command at the start of a segment. The parser below is
# the check; these only scan prose arguments that are not valid shell (a
# message with an apostrophe) handed to a command that might execute them.
_START = (r'(?:^|[;&|(`]\s*|\b(?:exec|nohup|time|command|nice|'
          r'xargs(?:\s+-\S+)*|timeout(?:\s+-\S+)*\s+\S+)\s+)')
_ENV_PREFIX = r'(?:env\s+(?:\w+=\S*\s+)*)?'
_GIT_OPTS = r'(?:\s+(?:-C\s+\S+|-c\s+\S+|--?[\w-]+(?:=\S+)?))*'

PRIVILEGE = re.compile(_START + _ENV_PREFIX + r'(?:sudo|doas|pkexec)\b')
SU = re.compile(_START + r'su(?:\s+-|\s+root|\s*$|\s+-c)')
PUSH = re.compile(_START + _ENV_PREFIX + r'git' + _GIT_OPTS + r'\s+push\b')
RAW_RUN = re.compile(
    _START + _ENV_PREFIX + r'(?:mpirun|mpiexec|orterun)\b'
    r'|' + _START + r'(?:bash\s+|sh\s+)?\S*\.run_start\b'
    r'|' + _START + r'(?:bash\s+|sh\s+)?\S*build-icon\.sh\b')

DENIED_PRIVILEGE = ('[agenticon] Denied: sudo/doas/pkexec/su are human-only '
                    '(hard rule 1). Record the exact command under "Needs '
                    'human" in lab_record/STATE.md and continue with work '
                    'that does not depend on it.')
DENIED_PUSH = ('[agenticon] Denied: git push is human-only (hard rule 1). The '
               'user pushes from the host. Commit with tools/bin/harness '
               'commit and continue.')
DENIED_RUN = ('[agenticon] Denied: builds and runs go through tools/bin/icon '
              'build, experiment and run (hard rule 2), which take the '
              'machine lock and register the result.')

# Every call the PreToolUse hook denies, one JSON line, under .harness/.
DENIALS_FILE = 'guard-denials.jsonl'


def denials(root, session_id=None):
    """The denial records, oldest first; only `session_id`'s when given."""
    try:
        lines = (Path(root) / '.harness' / DENIALS_FILE).read_text(
        ).splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if session_id is None or record.get('session') == session_id:
            out.append(record)
    return out


# Paths an agent may always write, whatever allowed-scope.write says: the lab
# record, deliverables and scratch (AGENTS.md hard rule 3). Relative to the
# repo root.
WRITE_ALWAYS = tuple(p + '/' for p in (LAB_RECORD_DIR, OUTPUT_DIR, TMP_DIR,
                                       BASELINE_DIR))
# The system scratch directories, also always writable: denying them blocked
# ordinary tools (compilers, pip, test runners) and protected nothing. A path
# there that resolves into the repository is judged by the repository's rules.
SYSTEM_TMP = ('/tmp', '/var/tmp')


# Evidence: written only by the CLIs (icon run, icon build, icon verify,
# icon quality), never by an agent's file tools or shell redirections, in any
# session. Verification reads these files; if the agent
# could edit summary.json, a baseline or a ledger record, every check behind
# them would be advisory. The CLIs write them from Python, which the hooks do
# not see. Relative to the repo root; a trailing '/' marks a directory.
EVIDENCE_PATHS = (LAB_RECORD_DIR + '/runs/', LAB_RECORD_DIR + '/builds/',
                  LAB_RECORD_DIR + '/verify/', LAB_RECORD_DIR + '/quality/',
                  BASELINE_DIR + '/', LAB_RECORD_DIR + '/runs.csv',
                  LAB_RECORD_DIR + '/builds.csv',
                  LAB_RECORD_DIR + '/dod-source.json',
                  LAB_RECORD_DIR + '/pr/')
DENIED_EVIDENCE = (
    '[agenticon] Denied: {path} is verification evidence (run records, '
    'build records, the verify ledger, quality records, baselines). Only the '
    'CLIs write it: icon run/build register runs, icon verify records checks, '
    'icon verify --set-baseline sets a baseline once. Replacing a baseline or '
    'correcting a record is a human action; file it under ## Needs human in '
    'lab_record/STATE.md.')


def evidence_name(root, path):
    """The EVIDENCE_PATHS entry `path` falls under, or None."""
    root = Path(root)
    target = Path(path)
    if not target.is_absolute():
        target = root / target
    for entry in EVIDENCE_PATHS:
        base = root / entry.rstrip('/')
        if entry.endswith('/'):
            if _is_within(target, base):
                return entry
        elif target.resolve() == base.resolve():
            return entry
    return None


def _is_within(path, base):
    try:
        Path(path).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


def check_write(root, path, scope=None):
    """Reason to deny a write to `path`, or None.

    `scope` is the allowed-scope.write list from solve.json (may be empty).
    Evidence (EVIDENCE_PATHS) is denied first, in every session: only the
    CLIs write it. Writes inside the scope and inside WRITE_ALWAYS are
    allowed. A write to a
    template path (BOILERPLATE_PATHS) is additionally denied unless the scope
    names it: a task session must not edit the harness it runs on, or the
    template drifts with every task.
    """
    root = Path(root)
    if not path:
        return None
    if evidence_name(root, path) is not None:
        return DENIED_EVIDENCE.format(path=path)
    target = Path(path)
    if not target.is_absolute():
        target = root / target
    for base in (root / p for p in WRITE_ALWAYS):
        if _is_within(target, base):
            return None
    for entry in scope or ():
        if _is_within(target, root / entry):
            return None
    if not _is_within(target, root) and any(
            _is_within(target, base)
            for base in SYSTEM_TMP + (tempfile.gettempdir(),)):
        return None
    template = _template_name(root, target)
    if template is not None:
        return ('[agenticon] Denied: this is a harness template path '
                f'({template}). A task session must not edit the harness it '
                'runs on (the template would drift with every task). If the '
                'task is to change this path, ask the human to name it in '
                'allowed-scope.write in solve.json.')
    scope_text = ', '.join(scope) if scope else '(empty)'
    return ('[agenticon] Denied: writes must stay inside '
            f'allowed-scope.write {scope_text}, lab_record/, '
            'workspace/output/, workspace/tmp/, tests/baseline/ or /tmp (hard rule '
            f'3). {path} is outside. If the target is part of the task, ask '
            'the human to widen allowed-scope.write in solve.json.')


def _template_name(root, target):
    """The BOILERPLATE_PATHS entry `target` falls under, or None."""
    for entry in BOILERPLATE_PATHS:
        if _is_within(target, root / entry):
            return entry
    return None




# --- Credentials -------------------------------------------------------------
#
# This layer keeps credentials out of transcripts and logs by accident and
# stops the obvious injected `cat ~/.ssh/id_rsa`. It does not keep them from
# an agent that goes looking: the CLIs need GH_TOKEN in the same environment
# the agent runs in, and an interpreter can read anything. Do not give the
# session credentials it does not need (docs/security.md).

SECRET_HOME_DIRS = ('.ssh', '.aws', '.azure', '.gnupg', '.kube',
                    '.config/gcloud', '.config/gh', '.cache/huggingface')
SECRET_HOME_FILES = ('.docker/config.json', '.git-credentials', '.netrc',
                     '.pypirc', '.npmrc', '.claude/.credentials.json',
                     '.claude.json', '.config/git/credentials',
                     '.local/share/opencode/auth.json',
                     '.local/share/opencode/opencode.db', '.bash_history',
                     '.zsh_history')
SECRET_HOME_PATHS = SECRET_HOME_DIRS + SECRET_HOME_FILES
SECRET_NAMES = ('.env', '.env.*', 'id_rsa', 'id_rsa.*', 'id_ed25519',
                'id_ed25519.*', 'id_ecdsa', 'id_ecdsa.*', 'id_dsa',
                'id_dsa.*', '*.pem', '*.p12', '*.pfx', '*.key',
                '.git-credentials', '.netrc', 'credentials.json')
SECRET_NAME_EXCEPTIONS = ('.env.example', '.env.sample', '.env.template',
                          '*.pub')
# Names a glob is tested against (`cat .en*`, `cat id_*`).
_SECRET_GLOB_NAMES = ('.env', '.netrc', '.git-credentials', 'id_rsa',
                      'id_ed25519', 'id_ecdsa', 'id_dsa')
_SECRET_WORD = (r'\w*(?:TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|'
                r'API_?KEY|PRIVATE_?KEY|ACCESS_KEY|_KEY|_AUTH|_PAT)(?:_\w*)?')
_SECRET_NAME = re.compile(_SECRET_WORD, re.I)
_SECRET_FILE = re.compile(
    r'(?:~\w*|\$\{?HOME\}?|/home/[^/\s\'"]+|/root)/\.(?:ssh|aws|azure|gnupg|'
    r'kube|netrc|git-credentials|pypirc|npmrc|docker/config\.json|config/gh|'
    r'config/gcloud|claude\.json|bash_history)\b|/proc/[^\s\'"]*environ\b|'
    r'/etc/g?shadow\b')
DENIED_SECRET = (
    '[agenticon] Denied: this reads credentials (an SSH or cloud key, a token '
    'file, a .env file, a token variable or the whole environment). The '
    'harness CLIs read the tokens they need themselves; an agent never needs '
    'to see them. To test that a variable is set, use `test -n "$NAME"`. If '
    'a tool fails for lack of a credential, record it under "Needs human" in '
    'lab_record/STATE.md.')


def _secret_var(name):
    return bool(_SECRET_NAME.fullmatch(name))


def is_secret(path):
    """Whether `path` (absolute, or relative to the cwd) holds credentials."""
    if not path:
        return False
    text = str(path)
    if re.fullmatch(r'/proc/.+/environ', os.path.normpath(text)) or (
            os.path.normpath(text) in ('/etc/shadow', '/etc/gshadow')):
        return True
    target = Path(os.path.expanduser(text))
    candidates = {os.path.abspath(target)}
    try:
        candidates.add(str(target.resolve()))
    except (OSError, RuntimeError):
        pass
    home = Path(os.path.expanduser('~'))
    for text in candidates:
        resolved = Path(text)
        name = resolved.name
        for entry in SECRET_HOME_PATHS:
            if _is_within(resolved, home / entry):
                return True
        if any(fnmatch.fnmatch(name, p) for p in SECRET_NAMES) and not any(
                fnmatch.fnmatch(name, p) for p in SECRET_NAME_EXCEPTIONS):
            return True
        if any(part in ('.ssh', '.gnupg') for part in resolved.parts):
            return True
    return False


def holds_secrets(path):
    """Whether `path` is a directory with a credential store under it (the
    home directory, /, ~/.config): reading it recursively reads them."""
    home = Path(os.path.expanduser('~'))
    target = Path(os.path.abspath(os.path.expanduser(str(path))))
    return any(_is_within(home / entry, target) for entry in SECRET_HOME_PATHS)


def _glob_component(pattern, name):
    if name.startswith('.') and not pattern.startswith('.'):
        return False  # * and ? do not match a leading dot
    return fnmatch.fnmatchcase(name, pattern)


def _glob_hits_secret(pattern):
    """Whether an absolute glob pattern can match a credential path."""
    home = Path(os.path.expanduser('~'))
    parts = Path(pattern).parts
    for entry in SECRET_HOME_PATHS:
        secret = (home / entry).parts
        if len(parts) >= len(secret) and all(
                _glob_component(p, s) for p, s in zip(parts, secret)):
            return True
    last = parts[-1] if parts else ''
    if len(re.sub(r'\[[^\]]*\]|[*?]', '', last)) < 2:
        return False  # `*` alone names nothing in particular
    return any(_glob_component(last, name) for name in _SECRET_GLOB_NAMES)


def check_read(path, recursive=False):
    """Reason to deny reading `path` with a file tool, or None. `recursive`
    marks a tool that reads every file below a directory (Grep)."""
    if is_secret(path) or (recursive and path and holds_secrets(path)):
        return DENIED_SECRET
    return None


_TOKEN_SHAPES = re.compile(
    r'\b(?:gh[pousr]_[A-Za-z0-9]{8,}|github_pat_\w{8,}|glpat-[\w-]{8,}|'
    r'sk-[\w-]{12,}|xox[abprs]-[\w-]{8,}|hf_[A-Za-z0-9]{8,}|'
    r'AKIA[0-9A-Z]{12,}|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{5,})')
_ASSIGNED_SECRET = re.compile(
    r'(\b' + _SECRET_WORD + r')(\s*[=:]\s*)("[^"]*"|\'[^\']*\'|\S+)', re.I)
_AUTH_HEADER = re.compile(
    r'((?:Authorization|X-[\w-]*(?:Key|Token|Auth)[\w-]*)\s*:\s*'
    r'(?:Bearer\s+|Basic\s+|token\s+)?)[^\s"\']+', re.I)
_URL_USERINFO = re.compile(r'(://[^/\s:@]+:)[^@\s/]+@')


def redact(text):
    """`text` with what looks like a credential replaced, for logs."""
    text = _AUTH_HEADER.sub(r'\1[redacted]', text)
    text = _ASSIGNED_SECRET.sub(r'\1\2[redacted]', text)
    text = _URL_USERINFO.sub(r'\1[redacted]@', text)
    return _TOKEN_SHAPES.sub('[redacted]', text)


# --- Shell commands ----------------------------------------------------------

DENIED_UNPARSED = (
    '[agenticon] Denied: the guard cannot read this command ({why}), so it '
    'cannot check it. Rewrite it more simply: balanced quotes, one step per '
    'command, text with quotes or newlines written to a file with the Write '
    'tool and passed by path.')
DENIED_INDIRECT = (
    '[agenticon] Denied: {what} comes from a variable or a substitution the '
    'guard cannot resolve, so it cannot tell what would run or be written. '
    'Spell it out as a literal (only $HOME, $PWD, $(pwd), a variable '
    'assigned earlier in the same command and a `for` list are followed).')
DENIED_PIPE_SHELL = (
    '[agenticon] Denied: this pipes computed text into a shell or an '
    'interpreter, which the guard cannot check. Write the script to a file '
    'under workspace/tmp/ and run that, or pass the code with -c.')
DENIED_DESTRUCTIVE = (
    '[agenticon] Denied: {what} discards work that git may not be able to '
    'bring back (uncommitted changes, untracked files, stashes or a branch). '
    'Commit what you want to keep with tools/bin/harness commit, or remove '
    'exactly the files you mean (inside allowed-scope.write). If a reset is '
    'really needed, record the exact command under "Needs human" in '
    'lab_record/STATE.md.')
DENIED_GIT_CONFIG = (
    '[agenticon] Denied: git configuration, remotes and GIT_* variables can '
    'hide a push or run a program on the next git call. Allowed on the '
    'command line: -c user.name/user.email, color.*, core.pager=cat, '
    'core.quotepath, advice.*; `git remote -v|show|get-url`. Anything else '
    'is the human\'s: record it under "Needs human" in lab_record/STATE.md.')
DENIED_HARNESS = (
    '[agenticon] Denied: `harness upgrade` replaces the harness (the guard '
    'included) and `harness init --force` deletes the lab record. Both are '
    'the human\'s to run, from their own terminal. Record the need under '
    '"Needs human" in lab_record/STATE.md.')
DENIED_ARGUMENT = (
    '[agenticon] Denied: `{name}` is passed to `{command}`, which may run '
    'it. {rule} If it is only text (a search pattern, a message), use grep, '
    'echo or a file instead.')

# Commands that treat their arguments as data: a hard-rule name among them
# is not run. Everything else that is handed `sudo`, `mpirun` or `git ...
# push` is denied, whatever wrapper it is.
_DATA_COMMANDS = frozenset((
    'echo', 'printf', 'grep', 'egrep', 'fgrep', 'rg', 'ag', 'ack', 'man',
    'which', 'type', 'whereis', 'apropos', 'hash', 'cat', 'head', 'tail',
    'less', 'more', 'wc', 'ls', 'stat', 'file', 'diff', 'cmp', 'sort', 'uniq',
    'cut', 'tr', 'nl', 'tac', 'md5sum', 'sha1sum', 'sha256sum', 'basename',
    'dirname', 'realpath', 'readlink', 'sed', 'awk', 'gawk', 'jq', 'touch',
    'mkdir', 'rm', 'rmdir', 'cp', 'mv', 'ln', 'chmod', 'tee', 'du', 'df',
    'test', '[', '[[', 'true', 'false', ':', 'cd', 'pushd', 'popd', 'unset',
    'read', 'wait', 'sleep', 'kill', 'pkill', 'pgrep', 'killall', 'ps',
    'tree', 'strings', 'nm', 'ldd', 'objdump', 'xxd', 'od', 'find', 'icon',
    'harness', 'for', 'select', 'case', 'function', '((', 'return', 'exit',
    'break', 'continue', 'shift', 'local', 'export', 'declare', 'typeset',
    'readonly', 'pwd', 'date', 'seq', 'column', 'fold', 'expr', 'let'))
# Wrappers that run the rest of their arguments as a command, with the
# options of each that take a separate value.
_WRAPPERS = {
    'env': {'-u', '--unset', '-C', '--chdir', '-S', '--split-string'},
    'exec': {'-a'}, 'nohup': set(), 'time': {'-f', '-o'},
    'command': set(), 'builtin': set(), 'nice': {'-n', '--adjustment'},
    'ionice': {'-c', '-n', '-p'}, 'stdbuf': {'-i', '-o', '-e'},
    'setsid': set(), 'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'xargs': {'-I', '-L', '-n', '-P', '-s', '-d', '-E', '-a', '-i'},
    'unbuffer': set(), 'chronic': set(), 'flock': {'-w', '-E'},
    'taskset': {'-p'}, 'numactl': {'-N', '-m', '-C', '-i', '-l', '-p'},
    'chrt': set(), 'strace': {'-o', '-e', '-p', '-s'},
    'ltrace': {'-o', '-e', '-p', '-s'}, 'setarch': set(), 'busybox': set(),
    'coproc': set()}
# Wrappers whose first non-option argument is a value, not the command.
_WRAPPER_VALUE = {'timeout', 'flock', 'taskset', 'chrt', 'setarch'}
_SHELLS = frozenset(('bash', 'sh', 'zsh', 'dash', 'ksh', 'fish', 'csh',
                     'tcsh', 'ash', 'mksh'))
_SHELL_VALUE_OPTIONS = {'-o', '-O', '+o', '+O', '--rcfile', '--init-file'}
_INTERPRETERS = re.compile(r'python[\d.]*|pypy[\d.]*|perl|ruby|node|nodejs|'
                           r'php|lua|Rscript')
_PRIVILEGED = frozenset(('sudo', 'doas', 'pkexec', 'su', 'run0', 'sudoedit'))
_LAUNCHERS = frozenset(('mpirun', 'mpiexec', 'orterun', 'srun', 'prun',
                        'mpiexec.hydra', 'build-icon.sh'))
_PUSHERS = frozenset(('git-push', 'git-send-pack', 'git-http-push'))
_ENV_DUMPERS = frozenset(('env', 'printenv', 'export', 'declare', 'typeset',
                          'set', 'compgen', 'readonly'))
# Variables that make the next git or shell call run a program.
_RISKY_ENV = re.compile(
    r'GIT_SSH(?:_COMMAND)?|GIT_EXTERNAL_DIFF|GIT_ASKPASS|SSH_ASKPASS|'
    r'GIT_CONFIG\w*|GIT_PROXY_COMMAND|GIT_EXEC_PATH|GIT_TEMPLATE_DIR|'
    r'BASH_ENV|ENV|PROMPT_COMMAND|LD_PRELOAD|LD_AUDIT')
_PAGER_ENV = re.compile(r'(?:GIT_)?(?:PAGER|EDITOR)|VISUAL|GIT_SEQUENCE_EDITOR'
                        r'|MANPAGER')
_BENIGN_PROGRAMS = ('', 'cat', 'less', 'more', 'true', ':', 'less -FRX',
                    'less -R', 'false')
# git -c keys a command line may set (lower case; '*' ends a prefix).
_GIT_CONFIG_ALLOWED = ('user.name', 'user.email', 'color.*', 'core.quotepath',
                       'core.autocrlf', 'core.filemode', 'core.abbrev',
                       'advice.*', 'log.date', 'log.decorate',
                       'merge.conflictstyle', 'commit.gpgsign',
                       'init.defaultbranch', 'safe.directory',
                       'diff.renames', 'diff.context', 'status.*',
                       'gc.auto', 'pull.rebase', 'pull.ff')
_GIT_GLOBAL_VALUE = {'-C', '-c', '--git-dir', '--work-tree', '--namespace',
                     '--config-env', '--super-prefix', '--exec-path'}
# Subcommands whose arguments are messages, patterns or revisions.
_GIT_DATA = frozenset(('commit', 'log', 'show', 'diff', 'status', 'add',
                       'grep', 'blame', 'ls-files', 'ls-tree', 'rev-parse',
                       'describe', 'shortlog', 'cat-file', 'show-ref', 'tag',
                       'merge-base', 'rev-list', 'name-rev', 'stash',
                       'notes', 'annotate', 'whatchanged', 'count-objects'))
_WHOLE_TREE = {'.', ':/', ':(top)', '*', './', ':/*'}
_CODE_FORBIDDEN = re.compile(
    r'[\'"]\s*(?:\S*/)?(?:sudo|doas|pkexec|mpirun|mpiexec|orterun)\b|'
    r'[\'"]\s*su\s+(?:-|root)|'
    r'[\'"](?:\S*/)?git[\'"]?\s*,?\s*(?:[\'"][^\'"]*[\'"]\s*,\s*)*[\'"]?\s*'
    r'push\b|[\'"]git\s[^\'"]*\bpush\b|'
    r'[\'"][^\'"]*build-icon\.sh|[\'"][^\'"]*\.run_start\b|'
    r'\bq[qxw]?\s*[(\[{</|!]\s*(?:\S*/)?(?:sudo|doas|pkexec|mpirun|mpiexec|'
    r'git\s[^)\]}>/|!]*\bpush)\b')
_CODE_ENV = (
    # Python: os.environ only with a literal, non-secret key, or `in`.
    (re.compile(r'\benviron\b(?!\s*(?:\[|\.get\s*\(|\.setdefault\s*\(|'
                r'\.pop\s*\()\s*[\'"]\w+[\'"])'),
     re.compile(r'\bin\s+os\.environ\b(?!\s*\.)|import\s+environ|'
                r'\bos\.environ\b(?=\s*(?:\[|\.get\s*\(|\.setdefault\s*\(|'
                r'\.pop\s*\()\s*[\'"]\w+[\'"])')),
    (re.compile(r'\bprocess\.env\b(?!\.\w|\[\s*[\'"]\w+[\'"])'), None),
    (re.compile(r'%ENV\b|\bENVIRON\b(?!\s*\[\s*"\w+")'), None))
_CODE_ENV_KEY = re.compile(
    r'(?:environ\s*(?:\[|\.get\s*\(|\.setdefault\s*\(|\.pop\s*\()|'
    r'getenv\s*\(|process\.env\s*\[|\$ENV\s*\{|ENVIRON\s*\[)\s*[\'"]?(\w+)|'
    r'process\.env\.(\w+)')
_HARMLESS_TARGETS = ('/dev/null', '/dev/stdout', '/dev/stderr', '/dev/tty',
                     '/dev/fd/*')
# Substitutions whose output is a timestamp, a count or a name, as in
# `log-$(date +%s).txt`: safe inside a path, never a command.
_HARMLESS_VALUE = re.compile(
    r'\$\$|\$\((?:date|nproc|hostname|whoami|uname)(?:\s+[-+][\w%:.+-]*)*'
    r'\s*\)')
_ASSIGNMENT = re.compile(r'([A-Za-z_]\w*)\+?=(.*)', re.S)
_MAX_VARIANTS = 24


class _Deny(Exception):

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class _Context:
    """What the guard knows while it walks one command."""

    def __init__(self, root, scope, cwd, paths):
        self.root = Path(root) if root else None
        self.scope = scope
        self.cwd = Path(cwd) if cwd else (self.root if root else None)
        self.paths = paths and root is not None
        self.hard_only = False
        self.vars = {}
        self.links = {}  # symbolic links made earlier in the command
        self.depth = 0

    def lookup(self, name):
        """Possible values of a variable, or None when unknown."""
        if name in self.vars:
            return self.vars[name]
        if name == 'HOME':
            return [os.path.expanduser('~')]
        if name == 'PWD':
            return [str(self.cwd)] if self.cwd else None
        if name in ('CLAUDE_PROJECT_DIR', 'HARNESS_ROOT') and self.root:
            return [str(self.root)]
        if name in ('RANDOM', 'SECONDS', 'EPOCHSECONDS', 'UID', 'BASHPID'):
            return ['0']
        return None


def _name(text):
    """The command name a word runs: no directory."""
    if text in ('.', '[', '[[', '((', ':'):
        return text
    return Path(text).name if text else ''


def _braces(text):
    """Simple brace expansion: a{b,c}d -> [abd, acd]; None if too many."""
    match = re.search(r'\{([^{}]*,[^{}]*)\}', text)
    if not match:
        return [text]
    out = []
    for option in match.group(1).split(','):
        expanded = _braces(text[:match.start()] + option + text[match.end():])
        if expanded is None:
            return None
        out += expanded
        if len(out) > _MAX_VARIANTS:
            return None
    return out


def _resolve(word, ctx):
    """The strings a word can expand to, or None when only the shell
    knows."""
    values = ['']
    for kind, text in word.parts:
        if kind == 'lit':
            options = [text]
        elif kind == 'var':
            options = ctx.lookup(text)
        elif _HARMLESS_VALUE.fullmatch(text):
            options = ['0']  # a number or a name: it cannot leave a directory
        else:
            options = None
        if options is None:
            return None
        values = [v + o for v in values for o in options]
        if len(values) > _MAX_VARIANTS:
            return None
    out = []
    for value in values:
        if value == '~' or value.startswith('~'):
            value = os.path.expanduser(value)
        expanded = _braces(value) if not word.quoted else [value]
        if expanded is None:
            return None
        out += expanded
    return out[:_MAX_VARIANTS] if len(out) <= _MAX_VARIANTS else None


def _text_scan(text):
    """Hard-rule patterns over text that is not valid shell."""
    for line in text.splitlines():
        if PRIVILEGE.search(line) or SU.search(line):
            return DENIED_PRIVILEGE
        if PUSH.search(line):
            return DENIED_PUSH
        if RAW_RUN.search(line):
            return DENIED_RUN
    return None


def _run_script(text, ctx, hard_only=False):
    """Checks `text` as a shell script the command would run."""
    if ctx.depth > shell.MAX_DEPTH:
        raise _Deny(DENIED_UNPARSED.format(why='nested too deeply'))
    try:
        simples = shell.parse(text)
    except shell.Unparsed as e:
        if hard_only or ctx.hard_only:
            reason = _text_scan(text)
            if reason:
                raise _Deny(reason)
            return
        raise _Deny(DENIED_UNPARSED.format(why=str(e)))
    saved = ctx.hard_only
    ctx.hard_only = saved or hard_only
    ctx.depth += 1
    try:
        for simple in simples:
            _check_simple(simple, ctx)
    finally:
        ctx.hard_only = saved
        ctx.depth -= 1


def _check_code(code):
    """Interpreter code: hard-rule commands in string literals, credential
    files, the environment."""
    match = _CODE_FORBIDDEN.search(code)
    if match:
        hit = match.group(0)
        if 'git' in hit:
            raise _Deny(DENIED_PUSH)
        if re.search(r'mpirun|mpiexec|orterun|build-icon|run_start', hit):
            raise _Deny(DENIED_RUN)
        raise _Deny(DENIED_PRIVILEGE)
    if _SECRET_FILE.search(code):
        raise _Deny(DENIED_SECRET)
    for pattern, allowed in _CODE_ENV:
        stripped = allowed.sub('', code) if allowed else code
        if pattern.search(stripped):
            raise _Deny(DENIED_SECRET)
    for match in _CODE_ENV_KEY.finditer(code):
        if _secret_var(match.group(1) or match.group(2) or ''):
            raise _Deny(DENIED_SECRET)


def _check_assignment(name, values, ctx):
    if _RISKY_ENV.fullmatch(name):
        raise _Deny(DENIED_GIT_CONFIG)
    if _PAGER_ENV.fullmatch(name) and (values is None or any(
            v.strip() not in _BENIGN_PROGRAMS for v in values)):
        raise _Deny(DENIED_GIT_CONFIG)


def _check_secret_words(simple, name):
    """Token variables expanded where their value would be seen."""
    if name in ('test', '[', '[['):
        return  # an existence test prints nothing
    for word in simple.words + [r.target for r in simple.redirects]:
        for var, raw in word.names:
            if not _secret_var(var):
                continue
            if re.fullmatch(r'\$\{\w+:?\+[^}]*\}', raw):
                continue  # ${NAME:+x} shows only that it is set
            raise _Deny(DENIED_SECRET)
        if any(kind == 'dyn' and text.startswith('${!')
               for kind, text in word.parts):
            raise _Deny(DENIED_SECRET)


def _strip_keywords(words):
    words = list(words)
    while words and not words[0].quoted and (
            words[0].literal in shell.KEYWORDS):
        words.pop(0)
    return words


def _variants(words, ctx):
    """([argv, ...], unresolved): each argv one way the words can expand;
    `unresolved` the indices only the shell can compute (kept raw)."""
    options, unresolved = [], set()
    for i, word in enumerate(words):
        values = _resolve(word, ctx)
        if values is None:
            unresolved.add(i)
            values = [word.raw]
        options.append(values or [''])
    argvs = [[]]
    for values in options:
        if len(argvs) * len(values) > _MAX_VARIANTS:
            values = values[:1]
        argvs = [argv + [v] for argv in argvs for v in values]
    return argvs, unresolved


def _check_simple(simple, ctx):
    words = _strip_keywords(simple.words)
    first = words[0].literal if words and not words[0].quoted else None
    if first in ('for', 'select'):
        _bind_loop(words, ctx)
        return
    if first == 'case':
        return
    if first == 'function':  # function NAME { body: the body is checked
        words = _strip_keywords(words[2:])
    if not ctx.hard_only and words:
        head = words[0].literal if not words[0].quoted else ''
        _check_secret_words(simple, _name(head or ''))
    argvs, unresolved = _variants(words, ctx)
    for argv in argvs:
        _check_argv(argv, unresolved, simple, ctx, words)
    if not words and ctx.paths and not ctx.hard_only:
        _check_paths('', [], set(), simple, ctx, set())


def _bind_loop(words, ctx):
    """`for NAME in WORDS`: NAME takes each resolvable word."""
    if len(words) < 2 or not words[1].literal:
        return
    values = []
    for word in words[3:]:
        resolved = None if word.glob else _resolve(word, ctx)
        if resolved is None:
            values = None
            break
        values += resolved
    if values is not None and len(values) > _MAX_VARIANTS:
        values = None
    ctx.vars[words[1].literal] = values


def _unwrap(args, unresolved, offset, ctx):
    """(command argv, wrappers seen, index offset) with wrapper commands
    and their options removed; assignments of `env` are checked."""
    wrappers = set()
    args = list(args)
    while args:
        name = _name(args[0])
        if name not in _WRAPPERS or offset in unresolved:
            break
        if name == 'command' and args[1:2] and args[1] in ('-v', '-V'):
            return [], wrappers, offset  # a lookup, not a run
        wrappers.add(name)
        args.pop(0)
        offset += 1
        takes_value = _WRAPPERS[name]
        while args and args[0].startswith(('-', '+')) and (
                offset not in unresolved):
            option = args.pop(0)
            offset += 1
            if option == '--':
                break
            if option in takes_value and args:
                args.pop(0)
                offset += 1
        if name == 'env':
            while args and offset not in unresolved and _ASSIGNMENT.fullmatch(
                    args[0]):
                match = _ASSIGNMENT.fullmatch(args.pop(0))
                offset += 1
                if not ctx.hard_only:
                    _check_assignment(match.group(1), [match.group(2)], ctx)
        if name in _WRAPPER_VALUE and args:
            args.pop(0)
            offset += 1
    return args, wrappers, offset


def _dumps_environment(name, rest, wrappers):
    """Whether a command prints every environment variable (tokens too)."""
    if name == 'printenv':
        return not [a for a in rest if not a.startswith('-')]
    if name == 'export':
        return not rest or rest == ['-p']
    if name in ('declare', 'typeset', 'readonly'):
        return all(re.fullmatch(r'-[a-zA-Z]+', a) for a in rest)
    if name == 'set':
        return not rest
    if name == 'compgen':
        return any(a in ('-v', '-e', '-A') for a in rest)
    if name == 'ps':
        return any(not a.startswith('-') and re.fullmatch(r'[a-zA-Z]*e\w*', a)
                   for a in rest)
    return False


def _check_argv(argv, unresolved, simple, ctx, words):
    """One simple command, one way its words expand."""
    offset = 0
    while offset < len(argv) and words[offset].parts and (
            words[offset].parts[0][0] == 'lit') and re.match(
            r'[A-Za-z_]\w*\+?=', words[offset].parts[0][1]):
        name = re.match(r'[A-Za-z_]\w*', words[offset].parts[0][1]).group(0)
        value = shell.Word(parts=_value_parts(words[offset]),
                           quoted=words[offset].quoted)
        values = _resolve(value, ctx)
        if not ctx.hard_only:
            _check_assignment(name, values, ctx)
        offset += 1
        if offset == len(argv):  # assignments only: they persist
            ctx.vars[name] = values
    alone = offset == len(argv)
    if alone:
        for word in words:  # every one of them persists
            name = re.match(r'[A-Za-z_]\w*', word.parts[0][1]).group(0)
            ctx.vars[name] = _resolve(shell.Word(
                parts=_value_parts(word), quoted=word.quoted), ctx)
    if alone:
        return
    had_env = _name(argv[offset]) == 'env' and offset not in unresolved
    args, wrappers, offset = _unwrap(argv[offset:], unresolved, offset, ctx)
    if not args:
        if had_env and not ctx.hard_only:
            raise _Deny(DENIED_SECRET)  # bare `env` prints the environment
        if ctx.paths and not ctx.hard_only:  # `exec > file`
            _check_paths('', [], set(), simple, ctx, wrappers)
        return
    if offset in unresolved:
        base = words[offset].raw.rsplit('/', 1)[-1]
        if '$' in base or '`' in base or '/' not in words[offset].raw:
            if ctx.hard_only:
                return
            raise _Deny(DENIED_INDIRECT.format(what='the command word'))
    if words[offset].literal is None and (
            re.search(r'\s', args[0]) or args[0] == '0'):
        if ctx.hard_only:
            return
        # `x='git push'; $x`: the shell splits the value into a command.
        raise _Deny(DENIED_INDIRECT.format(what='the command word'))
    name = _name(args[0])
    rest = args[1:]
    rest_unresolved = {i - offset - 1 for i in unresolved if i > offset}
    _check_hard(name, rest, rest_unresolved, simple, ctx, wrappers, args[0])
    if ctx.hard_only:
        return
    if name in _ENV_DUMPERS and _dumps_environment(name, rest, wrappers):
        raise _Deny(DENIED_SECRET)
    if name == 'ps' and _dumps_environment(name, rest, wrappers):
        raise _Deny(DENIED_SECRET)
    if name == 'printenv' and any(_secret_var(a) for a in rest):
        raise _Deny(DENIED_SECRET)
    if name == 'gh' and rest[:1] == ['auth'] and (
            'token' in rest or '-t' in rest or '--show-token' in rest):
        raise _Deny(DENIED_SECRET)
    if name in ('export', 'declare', 'typeset', 'local', 'readonly'):
        for i, arg in enumerate(rest):
            match = _ASSIGNMENT.fullmatch(arg)
            if match:
                _check_assignment(match.group(1), None if i in rest_unresolved
                                  else [match.group(2)], ctx)
                ctx.vars[match.group(1)] = (
                    None if i in rest_unresolved else [match.group(2)])
    if name in ('read', 'mapfile', 'readarray', 'getopts', 'printf'):
        for arg in rest:  # these assign: what was known is not any more
            ctx.vars.pop(arg, None)
    if name == 'unset':
        for arg in rest:
            ctx.vars[arg] = None
    for raw_arg in [w.raw for w in words] + [r.target.raw
                                             for r in simple.redirects]:
        if _SECRET_FILE.search(raw_arg) and name not in ('echo', 'printf'):
            raise _Deny(DENIED_SECRET)
    if ctx.paths:
        _check_paths(name, rest, rest_unresolved, simple, ctx, wrappers)
    elif name in ('cd', 'pushd', 'popd'):
        ctx.cwd = None


def _value_parts(word):
    """The parts of an assignment word after NAME=."""
    parts = list(word.parts)
    if parts and parts[0][0] == 'lit' and '=' in parts[0][1]:
        parts[0] = ('lit', parts[0][1].split('=', 1)[1])
    return parts


def _family(base):
    """The denial for a hard-rule command name, or None."""
    if base in _PRIVILEGED:
        return DENIED_PRIVILEGE
    if base in _PUSHERS:
        return DENIED_PUSH
    if base in _LAUNCHERS or base.endswith('.run_start'):
        return DENIED_RUN
    return None


def _script_argument(rest, unresolved):
    """(index of the -c string or None, index of the script file or None)
    in a shell's arguments."""
    has_c = False
    i = 0
    while i < len(rest):
        arg = rest[i]
        if i in unresolved or not arg.startswith(('-', '+')) or arg == '-':
            break
        if arg == '--':
            i += 1
            break
        if arg in _SHELL_VALUE_OPTIONS:
            i += 2
            continue
        if not arg.startswith('--') and 'c' in arg[1:]:
            has_c = True
        i += 1
    if i >= len(rest):
        return None, None
    return (i, None) if has_c else (None, i)


def _stdin_script(simple, ctx, code):
    """What a shell or interpreter with no script argument reads."""
    fed = False
    for redirect in simple.redirects:
        if redirect.op in ('<<', '<<-'):
            fed = True
            if code:
                _check_code(redirect.body or '')
            else:
                _run_script(redirect.body or '', ctx)
        elif redirect.op == '<<<':
            fed = True
            values = _resolve(redirect.target, ctx)
            if values is None:
                raise _Deny(DENIED_PIPE_SHELL)
            for value in values:
                _check_code(value) if code else _run_script(value, ctx)
        elif redirect.op == '<':
            fed = True
            reason = _family(_name(redirect.target.raw))
            if reason:
                raise _Deny(reason)
    if simple.piped and not fed:
        raise _Deny(DENIED_PIPE_SHELL)


def _check_hard(name, rest, unresolved, simple, ctx, wrappers, command):
    """Hard rules 1 and 2 for one command: the command itself, what it is
    handed to run, and (unless it treats arguments as data) every argument
    that names a hard-rule command."""
    reason = _family(name)
    if reason:
        raise _Deny(reason)
    if name == 'git':
        _check_git(rest, unresolved, ctx)
        return
    if name == 'harness' and (
            rest[:1] == ['upgrade']
            or (rest[:1] == ['init'] and '--force' in rest)):
        raise _Deny(DENIED_HARNESS)
    if 'xargs' in wrappers and (name in _SHELLS or name == 'eval'
                                or _INTERPRETERS.fullmatch(name)):
        raise _Deny(DENIED_PIPE_SHELL)
    if name in _SHELLS:
        c_index, file_index = _script_argument(rest, unresolved)
        if c_index is not None:
            if c_index in unresolved:
                raise _Deny(DENIED_INDIRECT.format(
                    what=f'the script given to {name} -c'))
            _run_script(rest[c_index], ctx)
            rest = rest[:c_index] + rest[c_index + 1:]
            unresolved = set()
        elif file_index is None:
            _stdin_script(simple, ctx, code=False)
    elif name in ('eval', 'ssh', 'watch'):
        parts = [a for i, a in enumerate(rest)]
        if name != 'eval':
            parts = [a for a in parts if not a.startswith('-')]
            parts = parts[1:] if name == 'ssh' else parts
        if parts and unresolved and name == 'eval':
            raise _Deny(DENIED_INDIRECT.format(what='the text given to eval'))
        if parts:
            _run_script(' '.join(parts), ctx, hard_only=name != 'eval')
        if name == 'ssh':
            for redirect in simple.redirects:
                if redirect.body:
                    _run_script(redirect.body, ctx, hard_only=True)
        return
    elif name == 'alias':
        for i, arg in enumerate(rest):
            if '=' in arg:
                if i in unresolved:
                    raise _Deny(DENIED_INDIRECT.format(what='an alias'))
                _run_script(arg.split('=', 1)[1], ctx)
        return
    elif _INTERPRETERS.fullmatch(name):
        code_at = next((i for i, a in enumerate(rest)
                        if re.fullmatch(r'-[a-zA-Z0-9]*[cep]', a)
                        and i not in unresolved), None)
        if code_at is not None and code_at + 1 < len(rest):
            _check_code(rest[code_at + 1])
            rest = rest[:code_at + 1] + rest[code_at + 2:]
        elif not [a for a in rest if not a.startswith('-')] and not any(
                a in ('-m',) for a in rest):
            _stdin_script(simple, ctx, code=True)
    elif name in ('awk', 'gawk', 'mawk'):
        for arg in rest:
            if not ctx.hard_only and (re.search(
                    r'\bENVIRON\b(?!\s*\[\s*"\w+")', arg) or any(
                    _secret_var(k) for k in re.findall(
                        r'ENVIRON\s*\[\s*"(\w+)"', arg))):
                raise _Deny(DENIED_SECRET)
            for literal in re.findall(r'"((?:[^"\\]|\\.)*)"', arg):
                reason = _text_scan(literal)
                if reason:
                    raise _Deny(reason)
    elif name == 'find':
        _check_find_exec(rest, unresolved, simple, ctx)
    if name in _DATA_COMMANDS and name != 'find':
        return
    if name == 'find':
        return
    seen_git = False
    for i, arg in enumerate(rest):
        base = _name(arg)
        reason = _family(base)
        if reason:
            raise _Deny(DENIED_ARGUMENT.format(
                name=base, command=name, rule=reason.split('Denied: ', 1)[1]
                .split('. ')[0] + '.'))
        if base == 'git':
            seen_git = True
        elif seen_git and arg == 'push':
            raise _Deny(DENIED_PUSH)
        if i in unresolved:
            continue
        if re.search(r'[\s;|&]', arg.strip()) and not (
                _INTERPRETERS.fullmatch(name)):
            _run_script(arg, ctx, hard_only=True)


def _check_find_exec(rest, unresolved, simple, ctx):
    """`find ... -exec CMD ;`: CMD is checked as a command of its own, with
    {} standing for the search roots."""
    roots = []
    for arg in rest:
        if arg.startswith('-') or arg in ('(', '!'):
            break
        roots.append(arg)
    roots = roots or ['.']
    i = 0
    while i < len(rest):
        if rest[i] in ('-exec', '-execdir', '-ok', '-okdir'):
            end = next((j for j in range(i + 1, len(rest))
                        if rest[j] in (';', '+')), len(rest))
            for root in roots:
                argv = [root if a == '{}' else a.replace('{}', root)
                        for a in rest[i + 1:end]]
                inner = shell.Simple(words=[shell.Word(parts=[('lit', a)],
                                                       quoted=True)
                                            for a in argv])
                _check_argv(argv, set(), inner, ctx, inner.words)
            i = end
        i += 1


def _option(arg, full, minimum=3):
    """Whether `arg` is `full` or a prefix git accepts for it."""
    arg = arg.split('=', 1)[0]
    return arg.startswith('--') and len(arg) >= minimum + 2 and (
        full.startswith(arg))


def _git_config_allowed(setting):
    key, _, value = setting.partition('=')
    key = key.lower()
    if key == 'core.pager' or key.startswith('pager.'):
        return value.strip() in _BENIGN_PROGRAMS + ('true', 'false')
    return any(key == a or (a.endswith('*') and key.startswith(a[:-1]))
               for a in _GIT_CONFIG_ALLOWED)


def _check_git(args, unresolved, ctx):
    """Reason to deny `git <args>` is raised; path writes are returned by
    _git_writes when paths are checked."""
    i = 0
    where = '.'  # the directory git works in: -C DIR
    while i < len(args):
        arg = args[i]
        if i in unresolved:
            break
        if arg in _GIT_GLOBAL_VALUE:
            if arg in ('-C', '--work-tree') and i + 1 < len(args):
                where = None if i + 1 in unresolved else args[i + 1]
            if arg in ('--config-env', '--exec-path'):
                raise _Deny(DENIED_GIT_CONFIG)
            if arg == '-c' and (i + 1 in unresolved or not _git_config_allowed(
                    args[i + 1] if i + 1 < len(args) else '')):
                raise _Deny(DENIED_GIT_CONFIG)
            i += 2
            continue
        if arg.startswith(('--config-env', '--exec-path=')):
            raise _Deny(DENIED_GIT_CONFIG)
        if arg.startswith('-'):
            i += 1
            continue
        break
    sub = args[i] if i < len(args) else ''
    rest = args[i + 1:]
    rest_unresolved = {j - i - 1 for j in unresolved if j > i}
    if i in unresolved:
        raise _Deny(DENIED_INDIRECT.format(what='the git subcommand'))
    if sub in ('push', 'send-pack', 'http-push'):
        raise _Deny(DENIED_PUSH)
    if sub.startswith('credential'):
        raise _Deny(DENIED_SECRET)
    flags = [a for a in rest if a.startswith('-')]
    shorts = ''.join(a[1:] for a in flags if not a.startswith('--'))

    def has(full, short=''):
        return any(_option(a, full) for a in flags) or (
            bool(short) and short in shorts)

    if sub == 'reset' and has('--hard'):
        raise _Deny(DENIED_DESTRUCTIVE.format(what='git reset --hard'))
    if sub == 'clean' and not has('--dry-run', 'n'):
        raise _Deny(DENIED_DESTRUCTIVE.format(what='git clean'))
    if sub == 'stash' and rest[:1] in (['drop'], ['clear']):
        raise _Deny(DENIED_DESTRUCTIVE.format(what=f'git stash {rest[0]}'))
    if sub == 'branch' and (has('--force', 'f') or 'D' in shorts or (
            'M' in shorts) or 'C' in shorts):
        raise _Deny(DENIED_DESTRUCTIVE.format(what='git branch -D/-f'))
    if sub == 'checkout' and (has('--force', 'f') or 'B' in shorts or (
            _WHOLE_TREE & set(rest))):
        raise _Deny(DENIED_DESTRUCTIVE.format(
            what='git checkout -f/-B or on the whole tree'))
    if sub == 'switch' and (has('--force', 'f') or 'C' in shorts or has(
            '--discard-changes') or has('--force-create')):
        raise _Deny(DENIED_DESTRUCTIVE.format(what='git switch -f/-C'))
    if sub == 'restore' and _WHOLE_TREE & set(rest) and not (
            has('--staged', 'S') and not has('--worktree', 'W')):
        raise _Deny(DENIED_DESTRUCTIVE.format(
            what='git restore on the whole tree'))
    if sub in ('filter-branch', 'filter-repo', 'update-ref', 'prune') or (
            sub == 'reflog' and rest[:1] in (['expire'], ['delete'])) or (
            sub == 'worktree' and rest[:1] == ['remove']
            and has('--force', 'f')) or (
            sub == 'gc' and any(a.startswith('--prune') for a in flags)):
        raise _Deny(DENIED_DESTRUCTIVE.format(what=f'git {sub}'))
    if sub == 'remote' and rest[:1] and rest[0] in (
            'add', 'set-url', 'rename', 'remove', 'rm', 'set-branches',
            'set-head'):
        raise _Deny(DENIED_GIT_CONFIG)
    if sub == 'config':
        reading = {'--get', '--get-all', '--get-regexp', '-l', '--list',
                   'get', 'list', '--show-origin', '--get-urlmatch'} & set(
                       rest)
        plain = [a for a in rest if not a.startswith('-')
                 and a not in ('set', 'unset')]
        if not reading and len(plain) != 1 and not (
                plain and _git_config_allowed('='.join(plain[:2]))):
            raise _Deny(DENIED_GIT_CONFIG)
    if sub == 'submodule' and 'foreach' in rest:
        tail = [a for a in rest[rest.index('foreach') + 1:]
                if not a.startswith('-')]
        _run_script(' '.join(tail), ctx)
    if sub == 'rebase':
        for j, arg in enumerate(rest):
            if arg in ('-x', '--exec') and j + 1 < len(rest):
                _run_script(rest[j + 1], ctx)
            elif arg.startswith('--exec='):
                _run_script(arg.split('=', 1)[1], ctx)
    if sub == 'bisect' and rest[:1] == ['run']:
        _run_script(' '.join(rest[1:]), ctx)
    if sub not in _GIT_DATA:
        if 'push' in rest:
            raise _Deny(DENIED_PUSH)
        for j, arg in enumerate(rest):
            reason = _family(_name(arg))
            if reason:
                raise _Deny(reason)
            value = arg.split('=', 1)[1] if arg.startswith('--') and (
                '=' in arg) else arg
            if j not in rest_unresolved and re.search(r'\s', value.strip()):
                _run_script(value, ctx, hard_only=True)  # --upload-pack=...
    if ctx.paths and not ctx.hard_only:
        saved = ctx.cwd
        ctx.cwd = _to_path(where, ctx) if where is not None else None
        try:
            for kind, path in _git_writes(sub, rest, rest_unresolved, has,
                                          ctx):
                _check_target(kind, path, ctx)
        finally:
            ctx.cwd = saved


def _git_writes(sub, rest, unresolved, has, ctx):
    """[(kind, path text or None)] a git subcommand writes in the work
    tree. None stands for a path the guard cannot resolve."""
    def paths(args, start=0):
        return [(None if (start + k) in unresolved else a)
                for k, a in enumerate(args) if not a.startswith('-')]

    if sub in ('checkout', 'restore'):
        if sub == 'restore' and has('--staged', 'S') and not has(
                '--worktree', 'W'):
            return []
        if '--' in rest:
            cut = rest.index('--') + 1
            return [('tree', p) for p in paths(rest[cut:], cut)]
        plain = [a for a in rest if not a.startswith('-')]
        skip = {'-s', '--source', '-b', '-B', '--orphan', '--conflict'}
        plain = [a for k, a in enumerate(rest) if not a.startswith('-')
                 and not (k and rest[k - 1] in skip)]
        if sub == 'restore':
            return [('tree', p) for p in plain]
        if len(plain) >= 2:
            return [('tree', p) for p in plain[1:]]
        if len(plain) == 1 and ctx.cwd and (ctx.cwd / plain[0]).exists():
            return [('tree', plain[0])]
        return []
    if sub == 'rm' and not has('--cached'):
        return [('tree', p) for p in paths(rest)]
    if sub == 'mv':
        return [('tree', p) for p in paths(rest)]
    if sub in ('apply', 'am') and not any(
            a in ('--check', '--stat', '--numstat', '--summary')
            for a in rest):
        directory = next((a.split('=', 1)[1] for a in rest
                          if a.startswith('--directory=')), '.')
        return [('tree', directory)]
    if sub in ('bundle', 'archive', 'format-patch'):
        out = [a.split('=', 1)[1] for a in rest
               if a.startswith(('--output=', '--output-directory='))]
        out += [rest[k + 1] for k, a in enumerate(rest[:-1])
                if a in ('-o', '--output', '--output-directory')]
        if sub == 'bundle' and rest[:1] == ['create']:
            out += [a for a in rest[1:] if not a.startswith('-')][:1]
        if sub == 'format-patch' and not out and '--stdout' not in rest:
            return [('in', '.')]
        return [('tree' if sub == 'format-patch' else 'file', p) for p in out]
    if sub == 'worktree' and rest[:1] == ['add']:
        plain = [a for k, a in enumerate(rest[1:]) if not a.startswith('-')
                 and rest[k] not in ('-b', '-B', '--reason')]
        return [('tree', p) for p in plain[:1]]
    if sub == 'clone':
        plain = [a for a in rest if not a.startswith('-')]
        return [('tree', plain[1])] if len(plain) > 1 else [('in', '.')]
    return []


# --- Paths a shell command touches -------------------------------------------

DENIED_UNRESOLVED = (
    '[agenticon] Denied: `{command}` writes or removes a path the guard '
    'cannot resolve ({why}), so it cannot tell whether it is inside '
    'allowed-scope.write. Name the target as a literal path.')
DENIED_CONTAINS = (
    '[agenticon] Denied: {path} contains {inner}, which {what}. A command '
    'that removes, moves or overwrites a whole directory must not reach it; '
    'name the files or subdirectories you mean.')
# Options that take a separate value, so the value is not read as a path.
_VALUE_OPTIONS = {
    'truncate': {'-s', '-r', '--size', '--reference'},
    'touch': {'-d', '-t', '-r', '--date', '--reference'},
    'ln': {'-t', '-S', '--suffix', '--target-directory'},
    'cp': {'-t', '-S', '--suffix', '--target-directory'},
    'mv': {'-t', '-S', '--suffix', '--target-directory'},
    'install': {'-t', '-m', '-o', '-g', '-S', '--mode', '--owner', '--group',
                '--target-directory'},
    'rsync': {'-e', '--rsh', '-f', '--filter', '--exclude', '--include',
              '--exclude-from', '--include-from', '--files-from', '--chmod',
              '--chown', '--log-file', '--backup-dir', '--suffix',
              '--link-dest', '--compare-dest', '--copy-dest', '--partial-dir',
              '-T', '--temp-dir', '--bwlimit', '--max-size', '--min-size',
              '--timeout', '--port', '--info', '--out-format'},
    'scp': {'-P', '-i', '-o', '-F', '-c', '-l', '-S', '-J'},
    'sort': {'-k', '-t', '-S', '-T', '--parallel', '--key',
             '--field-separator', '--buffer-size', '--temporary-directory'},
    'mkdir': {'-m', '--mode'},
    'tee': set(), 'rm': set(), 'rmdir': set(), 'shred': {'-n', '-s'},
    'unlink': set(), 'chmod': set(), 'chown': set(), 'chgrp': set(),
    'dd': set(), 'patch': {'-p', '-i', '-B', '-z', '-F'},
    'sed': {'-e', '-f', '--expression', '--file', '-l'},
    'perl': {'-e', '-E', '-I', '-M', '-m', '-F'},
    'unzip': {'-x'}, 'zip': {'-x', '-i'},
    'curl': {'-H', '-d', '-X', '-u', '-A', '-e', '-b', '-c', '-F', '-T',
             '--header', '--data', '--request', '--user', '--user-agent',
             '--data-raw', '--data-binary', '--form', '--retry',
             '--max-time', '--connect-timeout', '-m', '-w', '--write-out',
             '--cacert', '--proxy', '-x'},
    'wget': {'--header', '-U', '--user-agent', '-t', '--tries', '-T',
             '--timeout', '-a', '--append-output', '-o', '--output-file'}}
_WRITER_NAMES = frozenset(_VALUE_OPTIONS) - {'sort', 'curl', 'wget', 'zip',
                                             'perl', 'sed'}
_RECURSIVE_READERS = frozenset(('rg', 'ag', 'ack', 'rsync', 'tar', 'zip',
                                'scp'))


def _plain(name, rest, unresolved):
    """[(index, arg)] of the arguments that are not options or the values
    of options."""
    takes_value = _VALUE_OPTIONS.get(name, set())
    out = []
    skip = False
    only_paths = False
    for i, arg in enumerate(rest):
        if skip:
            skip = False
            continue
        if not only_paths and i not in unresolved:
            if arg == '--':
                only_paths = True
                continue
            if arg.startswith('-') and arg != '-':
                skip = arg in takes_value
                continue
        out.append((i, arg))
    return out


def _clusters(rest):
    """The letters of every single-dash option cluster."""
    return ''.join(a[1:] for a in rest
                   if re.fullmatch(r'-[a-zA-Z0-9]+', a))


def _option_value(rest, names):
    """Values of the named options: `-o V`, `--output V`, `--output=V`."""
    out = []
    for i, arg in enumerate(rest):
        if arg in names and i + 1 < len(rest):
            out.append((i + 1, rest[i + 1]))
        for name in names:
            if name.startswith('--') and arg.startswith(name + '='):
                out.append((i, arg.split('=', 1)[1]))
    return out


def _command_writes(name, rest, unresolved, ctx, wrappers):
    """[(kind, index or None, text)]: what the command writes. kind is
    'file' (that path), 'tree' (the path and all below it), 'in' (a new
    file inside that directory)."""
    plain = _plain(name, rest, unresolved)
    letters = _clusters(rest)
    longs = [a.split('=', 1)[0] for a in rest if a.startswith('--')]
    recursive = bool(set('rRa') & set(letters)) or bool(
        {'--recursive', '--archive'} & set(longs))
    out = []
    if name in ('rm', 'rmdir', 'shred', 'unlink'):
        out = [('tree', i, a) for i, a in plain]
    elif name in ('tee', 'truncate', 'touch', 'mkdir'):
        out = [('file', i, a) for i, a in plain]
    elif name in ('chmod', 'chown', 'chgrp'):
        targets = plain if any(a.startswith('--reference')
                               for a in rest) else plain[1:]
        out = [('tree' if recursive else 'file', i, a) for i, a in targets]
    elif name in ('cp', 'mv', 'install', 'rsync', 'scp', 'ln'):
        out = _copy_writes(name, rest, plain, recursive, ctx)
    elif name == 'dd':
        out = [('file', i, a[3:]) for i, a in plain if a.startswith('of=')]
    elif name == 'sed':
        in_place = any(re.fullmatch(r'-[nErsuz]*i.*', a) or a.startswith(
            '--in-place') for a in rest)
        has_script = any(a in ('-e', '-f', '--expression', '--file')
                         or a.startswith(('--expression=', '--file='))
                         for a in rest)
        if in_place:
            out = [('file', i, a) for i, a in
                   (plain if has_script else plain[1:])]
    elif name == 'perl':
        if any(re.fullmatch(r'-[a-zA-Z0-9]*i\S*', a) for a in rest):
            out = [('file', i, a) for i, a in plain]
    elif name == 'sort':
        out = [('file', i, a) for i, a in
               _option_value(rest, ('-o', '--output'))]
    elif name == 'patch':
        where = _option_value(rest, ('-d', '--directory'))
        out = [('tree', i, a) for i, a in where] or [('tree', None, '.')]
        out += [('file', i, a) for i, a in
                _option_value(rest, ('-o', '--output'))]
    elif name in ('tar', 'bsdtar'):
        mode = (rest[0] if rest and not rest[0].startswith('--') else '') + (
            letters)
        if 'x' in mode or '--extract' in longs:
            where = _option_value(rest, ('-C', '--directory'))
            out = [('tree', i, a) for i, a in where] or [('tree', None, '.')]
        elif 'c' in mode or '--create' in longs:
            out = [('file', i, a) for i, a in
                   _option_value(rest, ('-f', '--file'))]
            if not out and 'f' in mode and plain:
                skip = 1 if rest and not rest[0].startswith('-') else 0
                out = [('file',) + plain[skip]] if len(plain) > skip else []
    elif name == 'unzip':
        where = _option_value(rest, ('-d',))
        out = [('tree', i, a) for i, a in where] or [('tree', None, '.')]
    elif name == 'zip':
        out = [('file',) + plain[0]] if plain else []
    elif name == 'curl':
        out = [('file', i, a) for i, a in
               _option_value(rest, ('-o', '--output'))]
        if 'O' in letters or '--remote-name' in longs:
            out.append(('in', None, '.'))
    elif name == 'wget':
        out = [('file', i, a) for i, a in
               _option_value(rest, ('-O', '--output-document'))]
        if not out:
            where = _option_value(rest, ('-P', '--directory-prefix'))
            out = [('in', i, a) for i, a in where] or [('in', None, '.')]
    elif name == 'find':
        roots = []
        for i, arg in enumerate(rest):
            if arg.startswith('-') or arg in ('(', '!'):
                break
            roots.append((i, arg))
        roots = roots or [(None, '.')]
        if '-delete' in rest:
            out = [('tree', i, a) for i, a in roots]
        out += [('file', i, a) for i, a in _option_value(
            rest, ('-fprint', '-fprintf', '-fls', '-fprint0'))]
    elif name in ('awk', 'gawk', 'mawk'):
        for i, arg in enumerate(rest):
            out += [('file', None, target) for target in
                    re.findall(r'>>?\s*"([^"]+)"', arg)]
    if 'xargs' in wrappers and (name in _WRITER_NAMES or out or name in (
            'sed', 'perl')) and name not in ('tee',):
        raise _Deny(DENIED_UNRESOLVED.format(
            command=f'xargs {name}', why='the paths come from standard input'))
    return out


def _copy_writes(name, rest, plain, recursive, ctx):
    target = _option_value(rest, ('-t', '--target-directory'))
    if target:
        dest, sources = target[0], plain
    elif plain:
        dest, sources = plain[-1], plain[:-1]
    else:
        return []
    dest_index, dest_text = dest
    if name in ('scp', 'rsync') and re.match(r'[\w.@-]+:', dest_text):
        return []  # a remote destination is not a local write
    out = []
    moves = name == 'mv'
    if moves:
        out += [('tree', i, a) for i, a in sources]
    merges = name == 'rsync' or any(a.rstrip('/').endswith(('/.', '/*'))
                                    or a in ('.', '*') for _, a in sources)
    kind = 'tree' if (recursive or moves or name == 'rsync') else 'file'
    dest_path = _to_path(dest_text, ctx)
    into = bool(target) or dest_text.endswith('/') or len(sources) > 1 or (
        dest_path is not None and dest_path.is_dir())
    if name == 'ln' and not sources:
        return [('in', None, '.')]
    if merges and (recursive or name == 'rsync'):
        return out + [('tree', dest_index, dest_text)]
    if into:
        for _, source in sources:
            base = os.path.basename(source.rstrip('/'))
            out.append((kind, dest_index, os.path.join(dest_text, base)))
        return out
    return out + [(kind, dest_index, dest_text)]


def _to_path(text, ctx):
    """An absolute, normalised Path for a resolved argument, or None when
    it is relative and the directory is unknown. A symbolic link the same
    command made earlier (`ln -s ../../tools t; rm -rf t/x`) is followed;
    links that already exist are followed by check_write."""
    if os.path.isabs(text):
        path = os.path.normpath(text)
    elif ctx.cwd is None:
        return None
    else:
        path = os.path.normpath(os.path.join(str(ctx.cwd), text))
    for _ in range(4):
        for link, target in ctx.links.items():
            if path == link or path.startswith(link + os.sep):
                path = os.path.normpath(target + path[len(link):])
                break
        else:
            break
    return Path(path)


def _note_links(name, rest, unresolved, ctx):
    """Remembers `ln -s TARGET LINK` for the rest of the command."""
    if name != 'ln' or 's' not in _clusters(rest):
        return
    plain = _plain(name, rest, unresolved)
    if len(plain) != 2 or any(i in unresolved for i, _ in plain):
        return
    (_, target), (_, link) = plain
    link_path = _to_path(link, ctx)
    if link_path is None:
        return
    if link.endswith('/') or link_path.is_dir():
        link_path = link_path / os.path.basename(target.rstrip('/'))
    base = str(link_path.parent)
    ctx.links[str(link_path)] = os.path.normpath(
        target if os.path.isabs(target) else os.path.join(base, target))


def _harmless(path):
    return any(fnmatch.fnmatch(str(path), p) for p in _HARMLESS_TARGETS)


def _check_target(kind, text, ctx, glob=False):
    """Denies a write the rules do not allow. `text` is a resolved path,
    or None when it could not be resolved."""
    if text is None:
        raise _Deny(DENIED_UNRESOLVED.format(
            command='this command', why='a variable or a substitution'))
    if glob or re.search(r'[*?\[]', text):
        # A glob writes somewhere under its literal prefix.
        prefix = re.split(r'[*?\[]', text, maxsplit=1)[0]
        text = prefix.rsplit('/', 1)[0] if '/' in prefix else '.'
        text = text or '/'
        kind = 'tree'
    path = _to_path(text, ctx)
    if path is None:
        raise _Deny(DENIED_UNRESOLVED.format(
            command='this command',
            why='a relative path after a `cd` the guard could not follow'))
    if _harmless(path):
        return
    if is_secret(path):
        raise _Deny(DENIED_SECRET)
    probe = path / '.new-file' if kind == 'in' else path
    reason = check_write(ctx.root, str(probe), ctx.scope)
    if reason:
        raise _Deny(reason)
    if kind != 'tree':
        return
    for entry in EVIDENCE_PATHS:
        if _is_within(ctx.root / entry.rstrip('/'), path):
            raise _Deny(DENIED_CONTAINS.format(
                path=text, inner=entry, what='is verification evidence that '
                'only the CLIs write'))
    for entry in BOILERPLATE_PATHS:
        inner = ctx.root / entry
        if _is_within(inner, path) and not any(
                _is_within(inner, ctx.root / s) for s in ctx.scope or ()):
            raise _Deny(DENIED_CONTAINS.format(
                path=text, inner=entry, what='is part of the harness '
                'template'))


def _check_read(name, text, glob, recursive, ctx):
    if glob:
        path = _to_path(text, ctx)
        if path is not None and _glob_hits_secret(str(path)):
            raise _Deny(DENIED_SECRET)
        prefix = re.split(r'[*?\[]', text, maxsplit=1)[0]
        text = prefix.rsplit('/', 1)[0] if '/' in prefix else '.'
        text = text or '/'
        path = _to_path(text, ctx)
        if path is not None and is_secret(path):
            raise _Deny(DENIED_SECRET)
        return
    path = _to_path(text, ctx)
    if path is None:
        return
    if is_secret(path) or (recursive and holds_secrets(path)):
        raise _Deny(DENIED_SECRET)


def _check_paths(name, rest, unresolved, simple, ctx, wrappers):
    """Writes follow check_write (plus containment for whole directories);
    credential files are neither read nor written; `cd` moves the base."""
    if name in ('cd', 'pushd'):
        target = next(((i, a) for i, a in enumerate(rest)
                       if not a.startswith('-') or i in unresolved), None)
        if target is None:
            ctx.cwd = Path(os.path.expanduser('~'))
        elif target[0] in unresolved or target[1] == '-':
            ctx.cwd = None
        else:
            ctx.cwd = _to_path(target[1], ctx)
        return
    if name == 'popd':
        ctx.cwd = None
        return
    words = simple.words
    globs = {w.raw for w in words if w.glob}
    for redirect in simple.redirects:
        if redirect.op in ('<<', '<<-', '<<<'):
            continue
        raw = redirect.target.raw
        if redirect.op in ('>&', '<&') and re.fullmatch(r'\d+|-', raw):
            continue
        values = _resolve(redirect.target, ctx)
        writes = '>' in redirect.op
        if values is None:
            if writes:
                raise _Deny(DENIED_UNRESOLVED.format(
                    command=f'the redirection {redirect.op} {raw}',
                    why='a variable or a substitution'))
            continue
        for value in values:
            if writes:
                _check_target('file', value, ctx, redirect.target.glob)
            else:
                _check_read(name, value, redirect.target.glob, False, ctx)
    if not name:
        return
    letters = _clusters(rest)
    recursive = name in _RECURSIVE_READERS or (
        name in ('grep', 'egrep', 'fgrep', 'cp', 'zip', 'scp', 'du', 'ls',
                 'chmod', 'chown') and bool(set('rRa') & set(letters))
        or any(a in ('--recursive', '--archive', '--dereference-recursive')
               for a in rest)) and name not in ('ls', 'du')
    if name == 'find':
        recursive = bool({'-exec', '-execdir', '-ok', '-okdir'} & set(rest))
    for i, arg in enumerate(rest):
        if i in unresolved:
            continue
        value = arg.split('=', 1)[1] if arg.startswith('--') and (
            '=' in arg) else arg
        if value.startswith('-') or not value:
            continue
        is_glob = bool(globs) and bool(re.search(r'[*?\[]', value))
        _check_read(name, value, is_glob, recursive, ctx)
    for kind, index, text in _command_writes(name, rest, unresolved, ctx,
                                             wrappers):
        if index is not None and index in unresolved:
            raise _Deny(DENIED_UNRESOLVED.format(
                command=name, why=f'{rest[index]} is not a literal path'))
        is_glob = bool(globs) and bool(re.search(r'[*?\[]', text))
        _check_target(kind, text, ctx, is_glob)
    _note_links(name, rest, unresolved, ctx)


# --- Entry points ------------------------------------------------------------

def check_bash(root, command, scope=None, cwd=None, paths=True):
    """Reason to deny a Bash command, or None: hard rules 1 and 2,
    destructive git, credential reads and, with `paths`, the write rules
    (check_write, plus containment) for what the shell itself writes."""
    if not command or not command.strip():
        return None
    ctx = _Context(root, scope, cwd, paths)
    try:
        _run_script(command, ctx)
    except _Deny as denial:
        return denial.reason
    except RecursionError:
        return DENIED_UNPARSED.format(why='nested too deeply')
    return None


def check_command(command):
    """The command rules without the path rules (no root needed)."""
    return check_bash(None, command, paths=False)


def check_shell_paths(root, command, scope=None, cwd=None):
    """check_bash with the path rules; kept for callers of the old name."""
    return check_bash(root, command, scope, cwd)


def check_command_write(root, command):
    """Reason to deny a command that writes evidence from the shell."""
    reason = check_bash(root, command)
    if reason and ('verification evidence' in reason):
        return reason
    return None
