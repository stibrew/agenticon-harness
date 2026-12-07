"""The Claude Code PreToolUse policy: sudo and git push are human-only
(hard rule 1), builds and runs go through the CLIs (hard rule 2), writes stay
in scope and evidence is written only by the CLIs (hard rule 3). A denial is
the whole response; the agent records the request under Needs human."""
import fnmatch
import json
import os
import re
import shlex
from pathlib import Path

from harness.config import (BASELINE_DIR, BOILERPLATE_PATHS, LAB_RECORD_DIR,
                            MAINTENANCE_ENV, OUTPUT_DIR, TMP_DIR)

# A command word counts only at the start of a command segment, so that
# `grep sudo file` is not flagged. Quoted strings and heredoc bodies are
# data unless something executes them; _executable_parts decides that before
# these patterns run.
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


# Evidence: written only by the CLIs (icon run, icon build, icon verify,
# icon quality), never by an agent's file tools or shell redirections, in any
# session, maintenance included. Verification reads these files; if the agent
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


def check_write(root, path, scope=None, maintenance=None):
    """Reason to deny a write to `path`, or None.

    `scope` is the allowed-scope.write list from solve.json (may be empty).
    Evidence (EVIDENCE_PATHS) is denied first, in every session: only the
    CLIs write it. Writes inside the scope and inside WRITE_ALWAYS are
    allowed. A write to a
    template path (BOILERPLATE_PATHS) is additionally denied unless the scope
    names it: a task session must not edit the harness it runs on, or the
    template drifts with every task. A maintenance session (env
    HARNESS_MAINTENANCE truthy, or maintenance=True) bypasses that check.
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
    template = _template_name(root, target)
    if template is not None:
        if _is_maintenance(maintenance):
            return None
        return ('[agenticon] Denied: this is a harness template path '
                f'({template}). A task session must not edit the harness it '
                'runs on (the template would drift with every task). Record '
                'the change with `tools/bin/harness feedback add --target '
                '<path>`, or run the session '
                'with HARNESS_MAINTENANCE=1 to edit the template on purpose.')
    scope_text = ', '.join(scope) if scope else '(empty)'
    return ('[agenticon] Denied: writes must stay inside '
            f'allowed-scope.write {scope_text}, lab_record/, '
            'workspace/output/, workspace/tmp/ or tests/baseline/ (hard rule '
            f'3). {path} is outside. If the target is part of the task, ask '
            'the human to widen allowed-scope.write in solve.json.')


def _is_maintenance(explicit=None):
    if explicit is not None:
        return explicit
    return os.environ.get(MAINTENANCE_ENV, '').lower() in ('1', 'yes', 'true')


def _template_name(root, target):
    """The BOILERPLATE_PATHS entry `target` falls under, or None."""
    for entry in BOILERPLATE_PATHS:
        if _is_within(target, root / entry):
            return entry
    return None


# What executes a quoted string or a heredoc body. A string right after one
# of these prefixes is shell code (checked like a command line) or
# interpreter code (checked for string literals that start with a forbidden
# command, as in os.system('...') or ['git', 'push']). Every other quoted
# string or heredoc body is data: grep patterns, commit messages, file text.
_SHELLS = r'(?:(?:ba|z|da|k)?sh|ssh|su|eval|xargs|watch)'
_CODERS = r'(?:python[\d.]*|perl|ruby|node)'
_SHELL_STRING = re.compile(
    r'(?:\b(?:ba|z|da|k)?sh\s+(?:-\w+\s+)*-\w*c\s*|\beval\s+|'
    r'\bssh\s+(?:-\S+\s+)*\S+\s+|\bsu\s+(?:\S+\s+)*-c\s*|'
    r'\bwatch\s+(?:-\S+\s+)*)$')
_CODE_STRING = re.compile(r'\b' + _CODERS + r'\s+(?:-\S+\s+)*-[ce]\s*$')
_LAST_COMMAND = re.compile(r'(?:^|[;&|(]\s*)((?:\w+=\S*\s+)*(?:env\s+)?\S+)'
                           r'[^;&|(]*$')
_HEREDOC = re.compile(r'<<-?\s*([\'"]?)(\w+)\1')
_SUBSTITUTION = re.compile(r'\$\(([^)]*)\)|`([^`]*)`')
_CODE_FORBIDDEN = re.compile(
    r'[\'"]\s*(?:sudo|doas|pkexec|mpirun|mpiexec|orterun)\b|'
    r'[\'"]\s*su\s+(?:-|root)|'
    r'[\'"]git[\'"]?\s*,?\s*[\'"]?\s*push\b|'
    r'[\'"][^\'"]*build-icon\.sh|[\'"][^\'"]*\.run_start\b')


def _feeder(text_before):
    """'shell', 'code' or None: what runs a heredoc opened after text."""
    match = _LAST_COMMAND.search(text_before)
    word = Path(match.group(1).split()[-1]).name if match else ''
    if re.fullmatch(_SHELLS, word):
        return 'shell'
    if re.fullmatch(_CODERS, word):
        return 'code'
    return None


def _split_quotes(line, shell, code):
    """The line with data strings blanked; executed strings go to the
    shell or code lists. Command substitutions inside double quotes run, so
    they go to shell."""
    out, i = [], 0
    while i < len(line):
        ch = line[i]
        if ch == '\\':
            out.append(line[i:i + 2])
            i += 2
            continue
        if ch not in '\'"':
            out.append(ch)
            i += 1
            continue
        end = i + 1
        while end < len(line) and line[end] != ch:
            end += 2 if ch == '"' and line[end] == '\\' else 1
        if end >= len(line):  # unterminated: treat the rest as code
            out.append(line[i + 1:])
            break
        body = line[i + 1:end]
        before = ''.join(out)
        if _SHELL_STRING.search(before):
            shell.append(body)
        elif _CODE_STRING.search(before):
            code.append(body)
        elif ch == '"':
            shell.extend(a or b for a, b in _SUBSTITUTION.findall(body))
        out.append(' _ ')
        i = end + 1
    return ''.join(out)


def _executable_parts(command, depth=0):
    """(shell lines, code texts) of a command: what actually runs."""
    shell_lines, _, code = _parts(command, depth)
    return shell_lines, code


def _parts(command, depth=0):
    """(shell lines with quotes blanked, the same lines raw, code texts)."""
    shell_lines, raw_lines, code = [], [], []
    lines = command.replace('\\\n', ' ').splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        nested_shell = []
        bare = _split_quotes(line, nested_shell, code)
        shell_lines.append(bare)
        raw_lines.append(line)
        # Matched on the raw line, since the opener's quotes (<<'EOF') are
        # part of it, but only if the << survives outside quotes: `echo
        # "<<X"` must not hide the lines after it.
        heredoc = _HEREDOC.search(line) if '<<' in bare else None
        if heredoc:
            word = heredoc.group(2)
            strip = heredoc.group(0).startswith('<<-')
            body = []
            i += 1
            while i < len(lines) and (lines[i].strip() if strip
                                      else lines[i]) != word:
                body.append(lines[i])
                i += 1
            kind = _feeder(_split_quotes(line[:heredoc.start()], [], []))
            if kind == 'shell':
                nested_shell.append('\n'.join(body))
            elif kind == 'code':
                code.append('\n'.join(body))
        for text in nested_shell:
            if depth < 5:
                inner_shell, inner_raw, inner_code = _parts(text, depth + 1)
                shell_lines.extend(inner_shell)
                raw_lines.extend(inner_raw)
                code.extend(inner_code)
        i += 1
    return shell_lines, raw_lines, code


def check_command(command):
    """Reason to deny a shell command, or None.

    Only what runs counts: command positions of the command line, strings
    and heredocs handed to a shell (`bash -c`, `ssh host`, `eval`,
    `bash <<EOF`), command substitutions, and string literals in code handed
    to an interpreter (`python3 -c`, `python3 - <<EOF`). Text that only
    mentions a forbidden command (grep patterns, commit messages, a heredoc
    written to a file) is data.
    """
    shell_lines, raw_lines, code = _parts(command)
    for line in raw_lines:
        reason = _check_line(line)
        if reason:
            return reason
    for segment in shell_lines:
        if PRIVILEGE.search(segment) or SU.search(segment):
            return DENIED_PRIVILEGE
        if PUSH.search(segment):
            return DENIED_PUSH
        if RAW_RUN.search(segment):
            return DENIED_RUN
    for text in raw_lines:
        unquoted = _strip_single_quoted(text)
        if _SECRET_VAR.search(unquoted) or _SECRET_FILE.search(text):
            return DENIED_SECRET
    for text in code:
        if _SECRET_CODE.search(text) or _SECRET_FILE.search(text):
            return DENIED_SECRET
    for text in code:
        match = _CODE_FORBIDDEN.search(text)
        if match:
            hit = match.group(0)
            if 'git' in hit:
                return DENIED_PUSH
            if re.search(r'mpirun|mpiexec|orterun|build-icon|run_start', hit):
                return DENIED_RUN
            return DENIED_PRIVILEGE
    return None


# Commands that write the paths they are given: every non-option argument
# counts, except for copies, where only the destination does.
_WRITERS = ('tee', 'truncate', 'touch', 'rm', 'chmod', 'chown', 'ln', 'sed')
_COPIERS = ('cp', 'mv', 'install', 'rsync')
_REDIRECT = re.compile(r'(?:>>|>\|?)\s*([^\s;&|]+)')


def _written_paths(line):
    """Paths a shell line (quotes already blanked) writes."""
    paths = _REDIRECT.findall(line)
    for segment in re.split(r'&&|\|\||[;|]', _REDIRECT.sub(' ', line)):
        words = segment.split()
        while words and re.fullmatch(r'\w+=\S*|env|exec|nohup|time|command',
                                     words[0]):
            words = words[1:]
        if not words:
            continue
        name = Path(words[0]).name
        args = [w for w in words[1:] if not w.startswith('-')]
        if name == 'sed' and not any(w.startswith(('-i', '--in-place'))
                                     for w in words[1:]):
            continue
        if name in _WRITERS:
            paths += args
        elif name in _COPIERS and args:
            paths.append(args[-1])
        elif name == 'dd':
            paths += [w[3:] for w in words if w.startswith('of=')]
    return paths


def check_command_write(root, command):
    """Reason to deny a command that writes evidence from the shell, or None.

    Only what runs is scanned (see check_command); a path inside quotes is
    not seen. The ledger's dirty-harness rule backs this up: a pass recorded
    from a modified harness is never canonical."""
    if not command:
        return None
    shell_lines, _ = _executable_parts(command)
    for line in shell_lines:
        for path in _written_paths(line):
            if evidence_name(root, path) is not None:
                return DENIED_EVIDENCE.format(path=path)
    return None



# --- Command words, parsed the way the shell splits them ---------------------
#
# The patterns above read the command line as text. The checks below split
# each executed line into simple commands with shlex (quotes removed, as the
# shell would), drop variable assignments and wrappers such as env, nohup and
# timeout, and look at the command name and its arguments. That closes the
# spellings the text patterns miss: /usr/bin/git push, \git push,
# git 'push', VAR=x git push, git -c alias.p=push p.
#
# Neither layer can see what an interpreter does at run time (python3 -c
# with a computed string, a script file). The guard narrows the easy
# mistakes and the obvious injected commands; the sandbox the harness runs
# in (no push credentials, no sudo, a container) is the boundary. See
# docs/security.md.

DENIED_DESTRUCTIVE = (
    '[agenticon] Denied: {what} discards work that git may not be able to '
    'bring back (uncommitted changes, untracked files, stashes or a branch). '
    'Commit what you want to keep with tools/bin/harness commit, or remove '
    'exactly the files you mean (inside allowed-scope.write). If a reset is '
    'really needed, record the exact command under "Needs human" in '
    'lab_record/STATE.md.')
DENIED_GIT_CONFIG = (
    '[agenticon] Denied: git configuration that defines aliases, remotes, '
    'URL rewrites, credential helpers, hooks or an ssh command can hide a '
    'push or run code on the next git call. Leave git configuration to the '
    'human; record what you need under "Needs human" in lab_record/STATE.md.')
DENIED_INDIRECT = (
    '[agenticon] Denied: the git subcommand comes from a variable or a '
    'substitution, so the guard cannot tell what it is. Spell the subcommand '
    'out.')
DENIED_SECRET = (
    '[agenticon] Denied: this reads credentials (an SSH or cloud key, a token '
    'file, a .env file, a token variable or the whole environment). The '
    'harness CLIs read the tokens they need themselves; an agent never needs '
    'to see them. If a tool fails for lack of a credential, record it under '
    '"Needs human" in lab_record/STATE.md.')

_PUNCT = ';&|()<>'
# Wrappers that run the rest of their arguments as a command, with the
# options of each that take a separate value.
_WRAPPERS = {
    'env': {'-u', '--unset', '-C', '--chdir', '-S', '--split-string'},
    'exec': {'-a'}, 'nohup': set(), 'time': {'-f', '-o'},
    'command': set(), 'builtin': set(), 'nice': {'-n', '--adjustment'},
    'ionice': {'-c', '-n', '-p'}, 'stdbuf': set(), 'setsid': set(),
    'timeout': {'-s', '--signal', '-k', '--kill-after'},
    'xargs': {'-I', '-L', '-n', '-P', '-s', '-d', '-E', '-a', '-i'},
    'unbuffer': set(), 'chronic': set(), 'flock': {'-w', '-E'}}
# Wrappers whose first non-option argument is a value, not the command.
_WRAPPER_VALUE = {'timeout', 'flock'}
_SHELL_NAMES = {'bash', 'sh', 'zsh', 'dash', 'ksh', 'source', '.'}
_PRIVILEGED = {'sudo', 'doas', 'pkexec', 'su', 'run0', 'sudoedit'}
_LAUNCHERS = {'mpirun', 'mpiexec', 'orterun', 'srun', 'prun'}
_PUSHERS = {'git-push', 'git-send-pack', 'git-http-push'}
# git -c / git config keys that can redirect a push or run a program.
_GIT_RISKY_CONFIG = ('alias.', 'remote.', 'url.', 'credential.', 'include.',
                     'includeif.', 'core.hookspath', 'core.sshcommand',
                     'core.fsmonitor', 'core.gitproxy')
_GIT_GLOBAL_VALUE = {'-C', '-c', '--git-dir', '--work-tree', '--namespace',
                     '--config-env', '--super-prefix', '--exec-path'}
_WHOLE_TREE = {'.', ':/', ':(top)', '*', './', ':/*'}

# Credentials. Paths relative to the home directory, and file names
# anywhere; matching is on the resolved path, so a symlink does not hide one.
SECRET_HOME_DIRS = ('.ssh', '.aws', '.azure', '.gnupg', '.kube',
                    '.config/gcloud', '.config/gh')
SECRET_HOME_FILES = ('.docker/config.json', '.git-credentials', '.netrc',
                     '.pypirc', '.npmrc', '.claude/.credentials.json',
                     '.local/share/opencode/auth.json')
SECRET_HOME_PATHS = SECRET_HOME_DIRS + SECRET_HOME_FILES
SECRET_NAMES = ('.env', '.env.*', 'id_rsa', 'id_rsa.*', 'id_ed25519',
                'id_ed25519.*', 'id_ecdsa', 'id_ecdsa.*', '*.pem', '*.p12',
                '*.pfx', '.git-credentials', '.netrc', 'credentials.json')
SECRET_NAME_EXCEPTIONS = ('.env.example', '.env.sample', '.env.template',
                          '*.pub')
SECRET_ABSOLUTE = ('/etc/shadow', '/etc/gshadow', '/proc/*/environ',
                   '/proc/self/environ')
_SECRET_WORD = (r'\w*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|PRIVATE_?KEY|'
                r'CREDENTIALS?)\w*')
_SECRET_VAR = re.compile(r'\$\{?' + _SECRET_WORD + r'\b', re.I)
_SECRET_CODE = re.compile(
    r'(?:environ\s*(?:\[|\.get\s*\()|getenv\s*\()\s*[\'"]' + _SECRET_WORD
    + r'[\'"]|\benviron\s*\)|dict\(\s*os\.environ\s*\)', re.I)
_SECRET_FILE = re.compile(
    r'(?:~|\$\{?HOME\}?|/home/[^/\s\'"]+|/root)/\.(?:ssh|aws|azure|gnupg|kube|'
    r'netrc|git-credentials|pypirc|npmrc|docker/config\.json|config/gh|'
    r'config/gcloud)\b|/proc/(?:self|\d+|\*)/environ\b|/etc/g?shadow\b')
_SINGLE_QUOTED = re.compile(r"'[^']*'")


def _strip_single_quoted(text):
    """The shell expands nothing inside single quotes."""
    return _SINGLE_QUOTED.sub("''", text)


def _name(word):
    """The command name a word runs: no leading backslash, backquote or
    parenthesis, no directory."""
    return Path(word.lstrip('\\`(')).name if word else ''


def _tokens(line):
    lexer = shlex.shlex(line, posix=True, punctuation_chars=_PUNCT)
    lexer.whitespace_split = True
    lexer.commenters = ''
    return list(lexer)


def _segments(line):
    """[(argv, redirect targets written, redirect sources read)] for each
    simple command of one shell line; None when shlex cannot split it."""
    try:
        tokens = _tokens(line)
    except ValueError:
        return None
    out, argv, writes, reads = [], [], [], []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token and all(c in _PUNCT for c in token):
            if token in ('<(', '>(') or not ('<' in token or '>' in token):
                if argv or writes or reads:
                    out.append((argv, writes, reads))
                argv, writes, reads = [], [], []
                i += 1
                continue
            if argv and argv[-1].isdigit():  # 2> names a descriptor
                argv.pop()
            target = tokens[i + 1] if i + 1 < len(tokens) else ''
            i += 2
            if token.startswith('<<'):  # heredoc delimiter, herestring
                continue
            if token.endswith('&') and (target.isdigit() or target == '-'):
                continue  # 2>&1, >&-
            if '>' in token:
                writes.append(target)
            if '<' in token:
                reads.append(target)
            continue
        argv.append(token)
        i += 1
    if argv or writes or reads:
        out.append((argv, writes, reads))
    return out


def _unwrap(argv):
    """argv without leading assignments and wrapper commands."""
    args = list(argv)
    while args:
        if re.fullmatch(r'[A-Za-z_]\w*=.*', args[0], re.S):
            args.pop(0)
            continue
        name = _name(args[0])
        if name not in _WRAPPERS:
            break
        args.pop(0)
        takes_value = _WRAPPERS[name]
        while args and args[0].startswith('-') and args[0] != '-':
            option = args.pop(0)
            if option == '--':
                break
            if option in takes_value and args:
                args.pop(0)
        if name == 'env':
            while args and re.fullmatch(r'[A-Za-z_]\w*=.*', args[0], re.S):
                args.pop(0)
        if name in _WRAPPER_VALUE and args:
            args.pop(0)
    return args


def _dumps_environment(argv):
    """Whether a command prints every environment variable (tokens too)."""
    args = list(argv)
    while args and re.fullmatch(r'[A-Za-z_]\w*=.*', args[0], re.S):
        args.pop(0)
    if not args:
        return False
    name = _name(args[0])
    rest = args[1:]
    if name == 'env':
        return not _unwrap(args)
    if name == 'printenv':
        return not [a for a in rest if not a.startswith('-')]
    if name == 'export':
        return not rest or rest == ['-p']
    if name in ('declare', 'typeset'):
        return bool(rest) and all(re.fullmatch(r'-[px]+', a) for a in rest)
    if name == 'set':
        return not rest
    return False


def _check_git(args):
    """Reason to deny `git <args>`, or None."""
    configs = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in _GIT_GLOBAL_VALUE:
            if arg in ('-c', '--config-env') and i + 1 < len(args):
                configs.append(args[i + 1])
            i += 2
            continue
        if arg.startswith('--config-env='):
            configs.append(arg.split('=', 1)[1])
        if arg.startswith('-'):
            i += 1
            continue
        break
    if any(c.lower().startswith(_GIT_RISKY_CONFIG) for c in configs):
        return DENIED_GIT_CONFIG
    sub = args[i] if i < len(args) else ''
    rest = args[i + 1:]
    if '$' in sub or '`' in sub:
        return DENIED_INDIRECT
    if sub in ('push', 'send-pack', 'http-push'):
        return DENIED_PUSH
    if sub == 'reset' and '--hard' in rest:
        return DENIED_DESTRUCTIVE.format(what='git reset --hard')
    if sub == 'clean' and not any(a == '--dry-run' or re.fullmatch(
            r'-[a-zA-Z]*n[a-zA-Z]*', a) for a in rest):
        return DENIED_DESTRUCTIVE.format(what='git clean')
    if sub == 'stash' and rest[:1] in (['drop'], ['clear']):
        return DENIED_DESTRUCTIVE.format(what=f'git stash {rest[0]}')
    if sub == 'branch' and ('-D' in rest or (
            {'-d', '--delete'} & set(rest) and {'-f', '--force'} & set(rest))):
        return DENIED_DESTRUCTIVE.format(what='git branch -D')
    if sub == 'checkout' and ({'-f', '--force'} & set(rest)
                              or _WHOLE_TREE & set(rest)):
        return DENIED_DESTRUCTIVE.format(what='git checkout on the whole tree')
    if sub == 'restore' and _WHOLE_TREE & set(rest) and not (
            {'--staged', '-S'} & set(rest)
            and not {'--worktree', '-W'} & set(rest)):
        return DENIED_DESTRUCTIVE.format(what='git restore on the whole tree')
    if sub in ('filter-branch', 'filter-repo') or (
            sub == 'update-ref' and '-d' in rest) or (
            sub == 'reflog' and rest[:1] in (['expire'], ['delete'])):
        return DENIED_DESTRUCTIVE.format(what=f'git {sub}')
    if sub == 'config':
        reading = {'--get', '--get-all', '--get-regexp', '-l', '--list',
                   'get', 'list'} & set(rest)
        keys = [a for a in rest if not a.startswith('-')]
        if not reading and any(k.lower().startswith(_GIT_RISKY_CONFIG)
                               for k in keys):
            return DENIED_GIT_CONFIG
    return None


def _check_argv(argv):
    """Reason to deny one simple command, or None."""
    if _dumps_environment(argv):
        return DENIED_SECRET
    args = _unwrap(argv)
    if not args:
        return None
    name = _name(args[0])
    if name in _PRIVILEGED:
        return DENIED_PRIVILEGE
    if name in _PUSHERS:
        return DENIED_PUSH
    if name in _LAUNCHERS or name.endswith('.run_start') or (
            name == 'build-icon.sh'):
        return DENIED_RUN
    if name in _SHELL_NAMES:
        script = next((a for a in args[1:] if not a.startswith('-')), '')
        if _name(script).endswith('.run_start') or (
                _name(script) == 'build-icon.sh'):
            return DENIED_RUN
    if name == 'printenv' and any(re.fullmatch(_SECRET_WORD, a, re.I)
                                  for a in args[1:]):
        return DENIED_SECRET
    if name == 'git':
        return _check_git(args[1:])
    return None


def _check_line(line):
    for argv, _, _ in _segments(line) or ():
        reason = _check_argv(argv)
        if reason:
            return reason
    return None


# --- Paths a shell command touches -------------------------------------------

# Writers: every non-option argument is written; copiers: the destination.
_SHELL_WRITERS = ('tee', 'truncate', 'touch', 'rm', 'rmdir', 'shred',
                  'chmod', 'chown', 'chgrp', 'ln', 'mkdir', 'unlink')
_SHELL_COPIERS = ('cp', 'mv', 'install', 'rsync', 'scp')
# Option of a downloader or archiver that names the file it writes.
_OUTPUT_OPTIONS = {'curl': ('-o', '--output'),
                   'wget': ('-O', '--output-document'),
                   'tar': ('-C', '--directory'), 'unzip': ('-d',)}
# Writes that are never files on disk.
_HARMLESS_TARGETS = ('/dev/null', '/dev/stdout', '/dev/stderr', '/dev/tty',
                     '/dev/fd/*')
_GLOB = re.compile(r'[*?\[]')


def _argv_paths(args):
    """(written, read) path arguments of one unwrapped simple command."""
    if not args:
        return [], []
    name = _name(args[0])
    rest = args[1:]
    plain = [a for a in rest if not a.startswith('-')]
    written = []
    if name == 'sed':
        if any(a.startswith(('-i', '--in-place')) for a in rest):
            written = plain[1:]
    elif name in _SHELL_WRITERS:
        written = list(plain)
    elif name in _SHELL_COPIERS:
        target = next((rest[i + 1] for i, a in enumerate(rest[:-1])
                       if a in ('-t', '--target-directory')), None)
        target = target or next((a.split('=', 1)[1] for a in rest
                                 if a.startswith('--target-directory=')), None)
        written = [target] if target else plain[-1:]
    elif name == 'dd':
        written = [a[3:] for a in rest if a.startswith('of=')]
    elif name in _OUTPUT_OPTIONS:
        options = _OUTPUT_OPTIONS[name]
        for i, arg in enumerate(rest):
            if arg in options and i + 1 < len(rest):
                written.append(rest[i + 1])
            for option in options:
                if option.startswith('--') and arg.startswith(option + '='):
                    written.append(arg.split('=', 1)[1])
        mode = rest[:1] + [a for a in rest if a.startswith('-')]
        extracts = any(a == '--extract' or re.fullmatch(
            r'-?[a-zA-Z]*x[a-zA-Z]*', a) for a in mode)
        if name == 'tar' and not extracts:
            written = []
    read = [a.split('=', 1)[1] if a.startswith('--') and '=' in a else a
            for a in rest if not a.startswith('-') or
            (a.startswith('--') and '=' in a)]
    return written, read


def _expand(path, base):
    """`path` as an absolute Path, or None when the shell would expand
    something the guard cannot know (a variable other than HOME)."""
    home = os.path.expanduser('~')
    path = re.sub(r'\$\{?HOME\}?', home, path)
    if path == '~' or path.startswith('~/'):
        path = home + path[1:]
    if '$' in path or '`' in path or path.startswith('~') or base is None:
        return None
    match = _GLOB.search(path)
    if match:  # a glob writes somewhere under its literal prefix
        path = path[:match.start()].rsplit('/', 1)[0] if '/' in path[
            :match.start()] else ''
    target = Path(path)
    return target if target.is_absolute() else Path(base) / target


def _touched_paths(command, cwd):
    """(written, read) absolute paths of the shell lines that run. `cd` and
    `pushd` move the base for the rest of the command."""
    _, raw_lines, _ = _parts(command)
    written, read = [], []
    base = Path(cwd)
    for line in raw_lines:
        for argv, writes, reads in _segments(line) or ():
            args = _unwrap(argv)
            if args and _name(args[0]) in ('cd', 'pushd'):
                where = next((a for a in args[1:] if not a.startswith('-')),
                             '~')
                base = _expand(where, base)
                continue
            arg_writes, arg_reads = _argv_paths(args)
            for path in writes + arg_writes:
                target = _expand(path, base)
                if target is not None:
                    written.append(target)
            for path in reads + arg_reads:
                target = _expand(path, base)
                if target is not None:
                    read.append(target)
    return written, read


def is_secret(path):
    """Whether `path` (absolute, or relative to the cwd) holds credentials."""
    if not path:
        return False
    target = Path(os.path.expanduser(str(path)))
    candidates = {os.path.abspath(target)}
    try:
        candidates.add(str(target.resolve()))
    except (OSError, RuntimeError):
        pass
    home = Path(os.path.expanduser('~'))
    for text in candidates:
        resolved = Path(text)
        name = resolved.name
        if any(fnmatch.fnmatch(text, p) for p in SECRET_ABSOLUTE):
            return True
        for entry in SECRET_HOME_PATHS:
            if _is_within(resolved, home / entry):
                return True
        if any(fnmatch.fnmatch(name, p) for p in SECRET_NAMES) and not any(
                fnmatch.fnmatch(name, p) for p in SECRET_NAME_EXCEPTIONS):
            return True
        if any(part in ('.ssh', '.gnupg') for part in resolved.parts):
            return True
    return False


def check_read(path):
    """Reason to deny reading `path` with a file tool, or None."""
    return DENIED_SECRET if is_secret(path) else None


def _harmless(path):
    return any(fnmatch.fnmatch(str(path), p) for p in _HARMLESS_TARGETS)


def check_shell_paths(root, command, scope=None, cwd=None, maintenance=None):
    """Reason to deny what a shell command writes or reads, or None.

    Writes are held to the same rules as the Edit and Write tools
    (check_write: evidence never, the template only in maintenance, else
    allowed-scope.write and the always-writable directories); reads of
    credential files are denied. Relative paths start at `cwd` (the hook
    payload's), moved by `cd` within the command. A path built from a
    variable other than HOME is not seen, and neither is what an interpreter
    writes; the ledger's dirty-harness rule and the evidence checks back
    this up."""
    if not command:
        return None
    try:
        written, read = _touched_paths(command, cwd or root)
    except (OSError, RuntimeError):
        return None
    for path in read + written:
        if is_secret(path):
            return DENIED_SECRET
    for path in written:
        if _harmless(path):
            continue
        reason = check_write(root, str(path), scope, maintenance)
        if reason:
            return reason
    return None
