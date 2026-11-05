"""The issue is done only through a merged pull request that closes it.

With solve.json `github.issues`, finishing the work means handing the
session's record to the issue's repository for review:

1. `harness pr prepare` (after the definition of done holds, re-read from
   GitHub): emits the session artifact (lab record, deliverables,
   provenance; harness.artifact) into the clone named by solve.json
   `output.target-repo`, whose `origin` must be `github.repo`; checks the
   required artefacts (solve.json `github.pr.required`, globs relative to
   the artifact directory; DEFAULT_REQUIRED otherwise); commits it on a
   branch `issue-<N>-<session>` with the solve.json identity and the
   message `Closes owner/name#N`; leaves the clone on its own branch; writes
   the PR body to lab_record/pr/ and the push and PR commands under "Needs
   human" in STATE.md.
2. The human pushes the branch and opens the PR (AGENTS.md hard rule 1: the
   harness never pushes).
3. `harness pr status` asks GitHub: the PR from that branch is merged, its
   body still closes every issue, and every issue is closed. Only then is
   the status `done`, and only then does `harness session end
   --task-complete` accept the task.

lab_record/pr/ is evidence: only this CLI writes it.
"""
import re
from pathlib import Path

from harness import HarnessError, artifact, dod, gitutil, issues, labrecord
from harness import session, util
from harness.config import LAB_RECORD_DIR, Solve

PR_DIR = Path(LAB_RECORD_DIR) / 'pr'
RECORD = PR_DIR / 'pr.json'
DEFAULT_REQUIRED = ('lab_record/STATE.md', 'lab_record/log.md',
                    'lab_record/plan.md', 'lab_record/dod.md',
                    'lab_record/verify/ledger.jsonl', 'provenance.json')
CLOSING = r'\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+'
REMOTE = re.compile(r'github\.com[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?/?$')


def _issue_source(root):
    github = issues.source(Solve.load(root))
    if not github or not github.get('issues'):
        return None
    return github


def load(root):
    """The PR record, or None."""
    return util.read_json(Path(root) / RECORD)


def _check_target(solve, github):
    target = solve.output_target_repo
    if not target or not gitutil.is_repo(target):
        raise HarnessError('solve.json output.target-repo must be a local clone '
                           f"of {github['repo']}")
    origin = gitutil.run(target, 'remote', 'get-url', 'origin').stdout.strip()
    match = REMOTE.search(origin)
    if not match or match.group(1).lower() != github['repo'].lower():
        raise HarnessError(f'{target}: origin is {origin or "(none)"}, not '
                           f"{github['repo']}; the PR goes to the issue's "
                           'repository')
    if gitutil.is_dirty(target):
        raise HarnessError(f'{target} has uncommitted changes; commit or '
                           'stash them (the human decides) before pr prepare')
    return Path(target)


def _missing(out, patterns):
    return [p for p in patterns if not any(out.glob(p))]


def _title(found):
    first = found[0]
    refs = ', '.join(f"#{i['number']}" for i in found)
    title = f"Close {refs}: {first['title']}".strip().rstrip('.')
    return title if len(title) <= gitutil.SUBJECT_MAX else (
        title[:gitutil.SUBJECT_MAX - 3].rstrip() + '...')


def _body(root, solve, github, found, info):
    """The PR description: what it closes, and the evidence behind it."""
    from verification import ledger
    closes = '\n'.join(f"Closes {github['repo']}#{i['number']}"
                       for i in found)
    lines = [closes, '']
    for issue in found:
        lines.append(f"## {issue['title']} ({github['repo']}#"
                     f"{issue['number']})")
    harness = ' '.join(part for part in (
        info['harness_version'],
        f"(`{info['harness_commit']}`)" if info['harness_commit'] else '')
        if part)
    lines += ['', f"Session `{info['session']}`"
              + (f', harness {harness}' if harness else '')
              + f"; artefacts in `{info['path']}` ({info['files']} files).",
              '', '## Definition of done', '']
    for done, text, ids in dod.cited(root):
        evidence = []
        for record_id in ids:
            record = ledger.find(solve, record_id) or {}
            evidence.append(f"{record_id} ({record.get('kind', '?')}: "
                            f"{record.get('subject', '?')})")
        lines.append(f"- [{'x' if done else ' '}] {text}"
                     + (f" - evidence: {'; '.join(evidence)}"
                        if evidence else ''))
    runs = info.get('run_ids') or []
    lines += ['', '## Runs', '', ', '.join(f'`{r}`' for r in runs)
              if runs else 'none', '',
              'Prepared by `tools/bin/harness pr prepare`; the lab record '
              'and the ledger are in the artefact directory.']
    return '\n'.join(lines) + '\n'


def prepare(root, transport=None):
    """Commits the session artifact on a PR branch in the target clone.

    Returns {'branch', 'commit', 'body_file', ...}. Refuses unless the
    definition of done holds and every required artefact is present.
    """
    root = Path(root)
    github = _issue_source(root)
    if github is None:
        raise HarnessError('harness pr needs solve.json github.issues')
    dod.check_complete(root, transport=transport)
    solve = Solve.load(root)
    target = _check_target(solve, github)
    session_id = session.current(root).get('id') or ''
    if not session_id:
        raise HarnessError('no current session; start one first')
    found = [i for i in (util.read_json(root / issues.SNAPSHOT) or {})
             .get('issues', [])]
    numbers = '-'.join(str(i['number']) for i in found)
    branch = f"issue-{numbers}-{re.sub(r'[^\w.-]', '-', session_id)[:12]}"
    base = gitutil.current_branch(target)
    gitutil.git(target, 'switch', '-q', '-C', branch)
    out = None
    try:
        out, emitted = artifact.emit(solve, session_id)
        required = (github.get('pr') or {}).get('required') or list(
            DEFAULT_REQUIRED)
        missing = _missing(out, required)
        if missing:
            raise HarnessError('required artefacts missing from the session '
                               'record: ' + ', '.join(missing))
        rel = out.relative_to(target).as_posix()
        name, email = solve.git_identity
        refs = ', '.join(f"{github['repo']}#{i['number']}" for i in found)
        commit = gitutil.commit(
            target, _title(found),
            [f'Closes {refs}',
             f'Session {session_id}: lab record, deliverables, provenance.'],
            [rel], name, email)
    except Exception:
        if out is not None and out.exists():
            import shutil
            shutil.rmtree(out, ignore_errors=True)
        gitutil.run(target, 'switch', '-q', base)
        gitutil.run(target, 'branch', '-q', '-D', branch)
        raise
    gitutil.git(target, 'switch', '-q', base)
    provenance = artifact.load_manifest(out)
    info = {'session': session_id, 'path': rel, 'files': emitted['files'],
            'harness_version': provenance.get('harness_version', ''),
            'harness_commit': provenance.get('harness_git_commit', ''),
            'run_ids': provenance.get('run_ids', [])}
    body_file = root / PR_DIR / f'issue-{numbers}.md'
    body_file.parent.mkdir(parents=True, exist_ok=True)
    body_file.write_text(_body(root, solve, github, found, info))
    record = {'status': 'prepared', 'repo': github['repo'],
              'issues': [i['number'] for i in found], 'branch': branch,
              'base': base, 'target': str(target), 'commit': commit,
              'title': _title(found), 'session': session_id,
              'body_file': str(body_file), 'prepared': util.utc_now()}
    util.write_json(root / RECORD, record)
    labrecord.add_needs_human(
        root, f'git -C {target} push -u origin {branch}',
        f"then open the PR: https://github.com/{github['repo']}/compare/"
        f"{base}...{branch}?expand=1 with title \"{record['title']}\" and "
        f'the body in {body_file}. It closes {refs}; the task is done when '
        'it is merged (tools/bin/harness pr status)')
    return {**record, 'body_file': str(body_file)}


def _closes(pull, repo, numbers):
    """True when the PR body closes every issue in numbers."""
    return all(re.search(CLOSING + rf'(?:{re.escape(repo)})?#{n}\b',
                         pull.get('body') or '', re.I) for n in numbers)


def status(root, transport=None):
    """Asks GitHub where the prepared PR stands; updates and returns the
    record. Status: prepared (no PR yet), open, closed-unmerged,
    merged-not-closing, merged-issue-open, done."""
    root = Path(root)
    record = load(root)
    if not record:
        raise HarnessError('no PR prepared: run `tools/bin/harness pr '
                           'prepare`')
    transport = transport or issues.http
    repo = record['repo']
    owner = repo.split('/')[0]
    try:
        pulls, _ = transport('GET', f'{issues.API}/repos/{repo}/pulls?head='
                             f"{owner}:{record['branch']}&state=all"
                             '&per_page=20')
        state = 'prepared'
        if pulls:
            # A follow-up PR from the same branch (a file move after the
            # merge) must not hide the merged PR that closed the issue.
            closing = [p for p in pulls if p.get('merged_at')
                       and _closes(p, repo, record['issues'])]
            pull = max(closing or pulls, key=lambda p: p['number'])
            record.update(number=pull['number'], url=pull.get('html_url', ''))
            if not pull.get('merged_at'):
                state = 'open' if pull.get('state') == 'open' else \
                    'closed-unmerged'
            elif not _closes(pull, repo, record['issues']):
                state = 'merged-not-closing'
            else:
                record['merged_at'] = pull['merged_at']
                state = 'done'
                for number in record['issues']:
                    raw, _ = transport('GET', f'{issues.API}/repos/{repo}/'
                                       f'issues/{number}')
                    if raw.get('state') != 'closed':
                        state = 'merged-issue-open'
    except (OSError, ValueError, KeyError, issues.NotFound) as e:
        raise HarnessError(f'cannot read the PR state from GitHub: {e!r}') \
            from e
    record.update(status=state, checked=util.utc_now())
    util.write_json(root / RECORD, record)
    return record


def check_merged(root, transport=None):
    """Raises unless the issue's PR is merged and closed it. No-op without
    solve.json github.issues."""
    if _issue_source(root) is None:
        return None
    if not load(root):
        raise HarnessError('the work is done only through a PR that closes '
                           'the issue: run `tools/bin/harness pr prepare`, '
                           'then the human pushes and opens it')
    record = status(root, transport=transport)
    if record['status'] != 'done':
        where = record.get('url') or f"branch {record['branch']}"
        raise HarnessError(f"the PR ({where}) is not merged and closing the "
                           f"issue yet (status {record['status']}); the task "
                           'is done when it is')
    return record
