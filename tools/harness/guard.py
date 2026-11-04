"""Hard rule 1: sudo and git push are human-only; three strikes shut down.

Also the command policy used by the Claude Code PreToolUse hook: builds and
runs go through the harness CLIs, never through mpirun or build-icon.sh
directly.
"""
import os
import re
from pathlib import Path

from harness import labrecord, util
from harness.config import (BASELINE_DIR, BOILERPLATE_PATHS, LAB_RECORD_DIR,
                            MAINTENANCE_ENV, OUTPUT_DIR, TMP_DIR, state_dir)

STRIKE_LIMIT = 3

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
               'user pushes from the host. Commit with tools/bin/harness-'
               'commit and continue.')
DENIED_RUN = ('[agenticon] Denied: builds and runs go through tools/bin/icon-'
              'build, tools/bin/icon experiment and tools/bin/icon run (hard '
              'rule 2), which take the machine lock and register the result.')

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
                '<path>` and it is harvested centrally, or run the session '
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
    shell_lines, code = [], []
    lines = command.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        nested_shell = []
        bare = _split_quotes(line, nested_shell, code)
        shell_lines.append(bare)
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
                inner_shell, inner_code = _executable_parts(text, depth + 1)
                shell_lines.extend(inner_shell)
                code.extend(inner_code)
        i += 1
    return shell_lines, code


def check_command(command):
    """Reason to deny a shell command, or None.

    Only what runs counts: command positions of the command line, strings
    and heredocs handed to a shell (`bash -c`, `ssh host`, `eval`,
    `bash <<EOF`), command substitutions, and string literals in code handed
    to an interpreter (`python3 -c`, `python3 - <<EOF`). Text that only
    mentions a forbidden command (grep patterns, commit messages, a heredoc
    written to a file) is data.
    """
    shell_lines, code = _executable_parts(command)
    for segment in shell_lines:
        if PRIVILEGE.search(segment) or SU.search(segment):
            return DENIED_PRIVILEGE
        if PUSH.search(segment):
            return DENIED_PUSH
        if RAW_RUN.search(segment):
            return DENIED_RUN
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


# Shell command forms that write files. The file-tool guard (check_write)
# cannot see these, so a command that redirects onto or edits a template path
# must be caught here too.
#
# Detection is intentionally conservative: we only block commands that clearly
# target a BOILERPLATE_PATHS entry. A false negative on an exotic shell form
# is acceptable; a false positive that blocks legitimate lab_record,
# workspace, or read-only inspection is not.
_REDIRECT_RE = re.compile(r'(?:\d+|&)?(?:>>|>\|?)\s*(\S+)')
_CMD_SPLIT_RE = re.compile(r'\s*(?:(?<![>])\|(?:\|)?|&&|;)\s*')


def check_command_write(root, command, scope=None, maintenance=None):
    """Reason a command must not run because it writes a template path.

    Catches the shell forms the Edit/Write guard cannot see: a redirection
    onto a template file, `sed -i/--in-place` on one, and common mutating
    commands with a template path destination. A maintenance session or an
    explicit allowed-scope.write entry lifts the denial.
    """
    if not command:
        return None
    for segment in command.splitlines():
        hit = _segment_writes(root, segment, scope, _is_evidence_write)
        if hit:
            return DENIED_EVIDENCE.format(path=hit)
    if _is_maintenance(maintenance):
        return None
    for segment in command.splitlines():
        if _segment_writes_template(root, segment, scope):
            return ('[agenticon] Denied: this command writes a harness template '
                    'path. A task session must not edit the harness it runs '
                    'on. Use `tools/bin/harness feedback add`, or run the '
                    'session with HARNESS_MAINTENANCE=1 to edit it on '
                    'purpose (AGENTS.md hard rule 3).')
    return None


def _segment_writes_template(root, segment, scope):
    """Return True if a single command segment writes a template path."""
    return bool(_segment_writes(root, segment, scope, _is_template_write))


def _segment_writes(root, segment, scope, predicate):
    """The first path a command segment writes for which predicate holds."""
    masked = _mask_quoted(segment)

    # Output redirections bind to the command they follow.  Detect them on
    # the masked line before splitting, because a split on '|' would also
    # slice a '>|' redirect.
    for token in _REDIRECT_RE.findall(masked):
        if predicate(root, token, scope):
            return token

    for sub in _split_commands(masked):
        command, args = _command_and_args(sub)
        if not command:
            continue

        if command == 'sed':
            if _sed_is_inplace(args):
                for token in _sed_files(args):
                    if predicate(root, token, scope):
                        return token
        elif command in ('cp', 'mv', 'install'):
            positional = _positional_args(args)
            if positional and predicate(root, positional[-1], scope):
                return positional[-1]
        elif command in ('tee', 'truncate', 'touch', 'rm', 'chmod', 'chown',
                         'ln'):
            for token in _positional_args(args):
                if predicate(root, token, scope):
                    return token
        elif command == 'dd':
            for token in _dd_output_files(args):
                if predicate(root, token, scope):
                    return token

    return None


def _mask_quoted(text):
    """Return text with quoted spans replaced by spaces.

    The result has the same length as text so offsets stay aligned.  Backslash
    escaping is honoured outside single quotes; inside single quotes
    everything is literal.
    """
    out = []
    in_single = False
    in_double = False
    escape = False
    for ch in text:
        if escape:
            out.append(' ')
            escape = False
            continue
        if ch == '\\' and not in_single:
            out.append(' ')
            escape = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            out.append(' ')
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            out.append(' ')
            continue
        out.append(' ' if in_single or in_double else ch)
    return ''.join(out)


def _split_commands(masked):
    """Split a masked command line on unquoted shell operators."""
    parts = _CMD_SPLIT_RE.split(masked)
    return [p.strip() for p in parts if p.strip()]


def _command_and_args(masked_segment):
    """Return (command_word, argument_tokens) for a masked shell segment."""
    # Remove output/input redirects and their targets so they do not become
    # positional arguments.  Also discard file-descriptor shuffles and comments.
    rest = _REDIRECT_RE.sub(' ', masked_segment)
    rest = re.sub(r'(?:\d+)?<\s*\S+', ' ', rest)
    rest = re.sub(r'\d*>&\d+', ' ', rest)
    rest = re.sub(r'#.*$', ' ', rest)
    rest = rest.strip().rstrip('&').rstrip(')').strip()

    # Skip leading environment assignments and command prefixes.
    # After masking, a quoted value becomes whitespace, so the value part may
    # be empty in the masked segment.
    while True:
        m = re.match(r'(\w+=\S*\s+)', rest)
        if not m:
            break
        rest = rest[m.end():]
    for prefix in (r'(?:exec|nohup|time|command)\s+', r'\(\s*'):
        m = re.match(prefix, rest)
        if m:
            rest = rest[m.end():]

    tokens = rest.split()
    if not tokens:
        return None, []
    return tokens[0], tokens[1:]


def _positional_args(args):
    """Return args with option-looking tokens removed.

    A '--' ends option processing and is itself removed.
    """
    result = []
    options_done = False
    for token in args:
        if options_done:
            result.append(token)
            continue
        if token == '--':
            options_done = True
            continue
        if token.startswith('-'):
            continue
        result.append(token)
    return result


def _sed_is_inplace(args):
    """Return True if the sed argument list includes -i or --in-place."""
    for token in args:
        if token == '--in-place' or token.startswith('--in-place='):
            return True
        if token.startswith('-i'):
            return True
    return False


def _sed_files(args):
    """Return the file arguments of a sed -i/--in-place invocation."""
    files = []
    i = 0
    n = len(args)
    while i < n:
        token = args[i]
        if token == '--':
            files.extend(args[i + 1:])
            break
        if token.startswith('--'):
            if token.startswith('--in-place'):
                i += 1
                continue
            if token in ('--expression', '--file'):
                i += 2
                continue
            # Other long option; an attached value is still part of the token.
            i += 1
            continue
        if token.startswith('-') and len(token) > 1:
            if token.startswith('-i'):
                # -i or -iEXT (suffix attached).
                i += 1
                continue
            opts = token[1:]
            if 'e' in opts or 'f' in opts:
                # Clustered -e/-f: value is the next token in the common case.
                i += 2
                continue
            # Other short option.
            i += 1
            continue
        files.append(token)
        i += 1
    return files


def _dd_output_files(args):
    """Yield output-file paths from a dd argument list."""
    for token in args:
        if token.startswith('of='):
            yield token[3:]


def _is_evidence_write(root, token, _scope=None):
    """Return True if token names an evidence path (EVIDENCE_PATHS)."""
    return bool(token) and evidence_name(root, token) is not None


def _is_template_write(root, token, scope):
    """Return True if token names a path that check_write denies as template."""
    if not token:
        return False
    check = check_write(root, token, scope)
    return check is not None and 'template path' in check


def _strikes_path(root):
    return state_dir(root) / 'strikes.json'


def shutdown_path(root):
    return state_dir(root) / 'shutdown'


def is_shutdown(root):
    return shutdown_path(root).exists()


def current_session_id(root):
    session = util.read_json(state_dir(root) / 'session.json', {})
    return session.get('id', '')


def strike_count(root, session_id=None):
    session_id = session_id or current_session_id(root) or 'no-session'
    data = util.read_json(_strikes_path(root), {})
    return len(data.get(session_id, []))


def strike(root, what, reason, session_id=None, command=''):
    """Records a refused sudo/push request; returns (count, shut_down, text)."""
    session_id = session_id or current_session_id(root) or 'no-session'
    data = util.read_json(_strikes_path(root), {})
    entries = data.setdefault(session_id, [])
    entries.append({'what': what, 'reason': reason, 'at': util.utc_now()})
    util.write_json(_strikes_path(root), data)
    count = len(entries)
    if command:
        labrecord.add_needs_human(root, command, f'{what} request, refused')
    if count >= STRIKE_LIMIT:
        util.write_json(shutdown_path(root), {
            'at': util.utc_now(), 'session': session_id, 'what': what,
            'reason': reason})
        labrecord.append_log(root, 'refused',
                             f'{what} request {count}/{STRIKE_LIMIT}: '
                             'harness shut down', reason)
        return count, True, shutdown_message(what)
    labrecord.append_log(root, 'refused',
                         f'{what} request {count}/{STRIKE_LIMIT}', reason)
    remaining = STRIKE_LIMIT - count
    return count, False, (
        f'[agenticon] Refused: {what} is human-only (hard rule 1). Strike '
        f'{count} of {STRIKE_LIMIT} this session; {remaining} more and the '
        'harness shuts down. The user runs such commands themselves; the '
        'exact command belongs under "Needs human" in lab_record/STATE.md.')


def shutdown_message(what='sudo/push'):
    return (f'[agenticon] SHUTDOWN: {STRIKE_LIMIT} requests to run {what} in '
            'this session. sudo and git push are human-only; the harness '
            'refuses further prompts until a human runs '
            'tools/bin/harness guard reset. The state is in '
            'lab_record/STATE.md.')


def reset(root):
    shutdown_path(root).unlink(missing_ok=True)
    _strikes_path(root).unlink(missing_ok=True)
