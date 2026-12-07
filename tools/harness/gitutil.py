"""git helpers; commits are path-scoped and carry the solve.json identity."""
import subprocess

from harness import HarnessError, security

SUBJECT_MAX = 72
BODY_MAX_LINES = 2
FORBIDDEN_TRAILERS = ('co-authored-by', 'signed-off-by')


def run(repo, *args):
    """git in repo; the CompletedProcess, for callers that branch on rc."""
    return subprocess.run(['git', '-C', str(repo), *args],
                          capture_output=True, text=True)


def git(repo, *args, check=True):
    result = run(repo, *args)
    if check and result.returncode:
        raise HarnessError(
            f"git {' '.join(args)} failed in {repo}: {result.stderr.strip()}")
    return result.stdout


def is_repo(path):
    out = git(path, 'rev-parse', '--is-inside-work-tree', check=False)
    return out.strip() == 'true'


def head(repo):
    return git(repo, 'rev-parse', '--short', 'HEAD', check=False).strip()


def current_branch(repo):
    return git(repo, 'branch', '--show-current', check=False).strip()


def is_dirty(repo, exclude=()):
    lines = git(repo, 'status', '--porcelain', check=False).splitlines()
    return any(not line[3:].startswith(tuple(exclude)) for line in lines)


def dirty_label(repo):
    """'yes'/'no' for a dirty tree, the form the registries store."""
    return 'yes' if is_dirty(repo) else 'no'


def source_state(repo):
    """The commit/dirty/branch triple recorded for a build or run."""
    return {'git_commit': head(repo),
            'source_dirty': dirty_label(repo),
            'branch': current_branch(repo)}


def diff(repo):
    return git(repo, 'diff', 'HEAD', check=False)


def added_secrets(repo, revision='HEAD', scan_allow=()):
    """Secret shapes in the lines `git diff <revision>` adds."""
    if revision.startswith('-'):
        raise HarnessError(f'not a revision or range: {revision!r}')
    return security.scan_diff(git(repo, 'diff', '-U0', '--no-color',
                                  '--no-ext-diff', revision, '--'),
                              scan_allow)


def validate_message(subject, lines):
    problems = []
    subject = subject.strip()
    if not subject:
        problems.append('empty subject')
    if len(subject) > SUBJECT_MAX:
        problems.append(f'subject longer than {SUBJECT_MAX} characters')
    if '\n' in subject:
        problems.append('subject must be one line')
    if subject.endswith('.'):
        problems.append('subject ends with a period')
    if len(lines) > BODY_MAX_LINES:
        problems.append(f'more than {BODY_MAX_LINES} detail lines')
    for line in lines:
        if '\n' in line:
            problems.append('a detail line contains a newline')
        if line.strip().lower().startswith(FORBIDDEN_TRAILERS):
            problems.append('trailers are not allowed')
    if problems:
        raise HarnessError('commit message rejected: ' + '; '.join(problems))
    return subject if not lines else subject + '\n\n' + '\n'.join(lines)


def commit(repo, subject, lines, paths, name, email, scan_allow=()):
    """Stages exactly paths and commits them; returns the short hash."""
    if not name or not email:
        raise HarnessError('solve.json git.user-name / git.user-email are '
                           'empty; ask the human for the identity')
    if not paths:
        raise HarnessError('no paths given; commits are path-scoped')
    message = validate_message(subject, lines)
    specs = [f':(literal){p}' for p in paths]
    git(repo, 'add', '--', *specs)
    security.refuse(security.scan_diff(
        git(repo, 'diff', '--cached', '-U0', '--no-color', '--no-ext-diff',
            '--', *specs), scan_allow), 'commit')
    git(repo, '-c', f'user.name={name}', '-c', f'user.email={email}',
        'commit', '--no-verify', '-m', message, '--', *specs)
    return head(repo)
