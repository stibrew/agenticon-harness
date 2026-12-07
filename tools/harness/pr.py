"""The issue is done only through a merged pull request that closes it.

With solve.json `github.issues`, finishing the work means handing the
issue's deliverables to its repository for review. A PR carries
deliverables only (human ruling 2026-11-09, PRs #56/#57 carried 554 files
of session record): the session record stays in the instance.

1. `harness pr prepare [--issue N | --packet NAME]`, after the definition of
   done of the issues it closes holds (re-read from GitHub):
   - scope: the plain form closes every issue of `github.issues`; `--issue
     N` one of them; `--packet NAME` the entry of solve.json
     `github.packets`: {"NAME": {"issues": [N, ...], "paths": [...],
     "branch": "<work branch>", "checkout": "<its worktree>"}}.
   - branch `packet-<NAME>` (or `issue-<N...>-<session>`) is built from
     the base branch (`github.pr.base`, default main) in a git worktree
     under workspace/tmp/pr-worktrees/, so the clone named by
     `output.target-repo` (origin must be `github.repo`) never switches.
   - it commits, with the solve.json identity: each issue's report folder
     workspace/output/reports/issue-N/ (report.md required) as
     `<milestone-slug>/issue-N/` (the issue's milestone title, slugged;
     `issue-N/` without a milestone), and the code paths the scope declares
     (the packet's `paths`, `github.pr.paths` otherwise) as they are on the
     packet's `branch` (default `output.work-branch`).
   - the session artifact (lab record without runs, provenance, solve.json)
     goes to workspace/output/artefacts/<packet-NAME | issue-N...>/; the
     required artefacts (`github.pr.required`) are checked there.
   - the PR body (Closes for every issue, each issue's items with their
     evidence) and the record go to lab_record/pr/; the push and PR commands
     under "Needs human" in STATE.md.
2. The human pushes the branch and opens the PR (AGENTS.md hard rule 1).
3. `harness pr status [--issue N | --packet NAME]` asks GitHub: the PR is
   merged, its body still closes every issue, and every issue is closed.
   `check_merged` (session end --task-complete) holds when every issue of
   `github.issues` is closed by a merged PR: the whole-task PR, an issue PR
   or a packet PR.

lab_record/pr/ is evidence: only this CLI writes it.
"""
import re
import shutil
from pathlib import Path

from harness import HarnessError, artifact, dod, gitutil, issues, labrecord
from harness import security, session, util
from harness.config import LAB_RECORD_DIR, OUTPUT_DIR, TMP_DIR, Solve

PR_DIR = Path(LAB_RECORD_DIR) / 'pr'
RECORD = PR_DIR / 'pr.json'
REPORTS_DIR = Path(OUTPUT_DIR) / 'reports'
REPORT = 'report.md'
LOCAL_ARTEFACTS = Path(OUTPUT_DIR) / artifact.LOCAL_ARTEFACTS_DIR
WORKTREES = Path(TMP_DIR) / 'pr-worktrees'
DEFAULT_REQUIRED = ('lab_record/STATE.md', 'lab_record/log.md',
                    'lab_record/plan.md', 'lab_record/dod.md',
                    'lab_record/verify/ledger.jsonl', 'provenance.json')
CLOSING = r'\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+'
REMOTE = re.compile(r'github\.com[:/]+([\w.-]+/[\w.-]+?)(?:\.git)?/?$')
PACKET_NAME = re.compile(r'^[\w.-]+$')


def _issue_source(root):
    github = issues.source(Solve.load(root))
    if not github or not github.get('issues'):
        return None
    return github


def packets(github):
    """solve.json github.packets as {name: {issues, paths, branch}}."""
    found = github.get('packets') or {}
    if not isinstance(found, dict) or not all(
            isinstance(v, dict) and isinstance(v.get('issues'), list)
            for v in found.values()):
        raise HarnessError('solve.json github.packets must be {"NAME": '
                           '{"issues": [N, ...], "paths": [...], "branch": '
                           '"..."}} (0.12.0; `harness upgrade` migrates the '
                           'older keys)')
    return {str(k): {'issues': [int(n) for n in v['issues']],
                     'paths': list(v.get('paths') or []),
                     'branch': v.get('branch') or ''}
            for k, v in found.items()}


def record_path(issue=None, packet=None):
    """Where the PR record lives: pr.json for the whole task, issue-<N>.json
    for the PR of one issue, packet-<name>.json for a packet."""
    if packet is not None:
        return PR_DIR / f'packet-{packet}.json'
    return RECORD if issue is None else PR_DIR / f'issue-{int(issue)}.json'


def load(root, issue=None, packet=None):
    """The PR record, or None."""
    return util.read_json(Path(root) / record_path(issue, packet))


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


def _shorten(title):
    return title if len(title) <= gitutil.SUBJECT_MAX else (
        title[:gitutil.SUBJECT_MAX - 3].rstrip() + '...')


def _title(found, packet=None):
    refs = ', '.join(f"#{i['number']}" for i in found)
    if packet is not None:
        return _shorten(f'Packet {packet}: close {refs}')
    return _shorten(f"Close {refs}: {found[0]['title']}".strip().rstrip('.'))


def slug(text):
    """A milestone title as a folder name: 'Sprint 1: Port' ->
    'sprint-1-port'."""
    return re.sub(r'[^a-z0-9]+', '-', (text or '').lower()).strip('-')


def report_folder(issue):
    """Where issue's report lands in the issue repository."""
    prefix = slug(issue.get('milestone_title', ''))
    name = f"issue-{issue['number']}"
    return f'{prefix}/{name}' if prefix else name


def _scope(github, issue, packet):
    """(issue numbers, label, code paths, source branch) of what the PR
    closes; an empty branch means output.work-branch."""
    pr_config = github.get('pr') or {}
    if packet is not None:
        if issue is not None:
            raise HarnessError('--issue and --packet are exclusive')
        known = packets(github)
        if packet not in known:
            raise HarnessError(f'packet {packet!r} is not in solve.json '
                               'github.packets')
        if not PACKET_NAME.match(packet):
            raise HarnessError(f'packet name {packet!r}: letters, digits, '
                               '".", "_" and "-" only (it names a branch)')
        numbers = known[packet]['issues']
        stray = [n for n in numbers if n not in github['issues']]
        if not numbers or stray:
            raise HarnessError(f'packet {packet!r}: '
                               + (', '.join(f'#{n}' for n in stray)
                                  + ' not in solve.json github.issues'
                                  if stray else 'no issues'))
        return (numbers, f'packet-{packet}', known[packet]['paths'],
                known[packet]['branch'])
    if issue is not None:
        if int(issue) not in github['issues']:
            raise HarnessError(f"{github['repo']}#{issue} is not in solve.json "
                               'github.issues')
        numbers = [int(issue)]
    else:
        numbers = list(github['issues'])
    label = 'issue-' + '-'.join(str(n) for n in numbers)
    return numbers, label, list(pr_config.get('paths') or []), ''


def _check_dod(root, github, numbers, whole, transport):
    if whole:
        dod.check_complete(root, transport=transport)
        return
    issues.sync(root, transport=transport)
    for number in numbers:
        dod.check_issue_complete(root, github['repo'], number,
                                 transport=transport, sync=False)


def _reports(root, numbers):
    """{number: report directory}; refuses when an issue has none."""
    found, missing = {}, []
    for number in numbers:
        folder = root / REPORTS_DIR / f'issue-{number}'
        if (folder / REPORT).is_file():
            found[number] = folder
        else:
            missing.append(f'{REPORTS_DIR}/issue-{number}/{REPORT}')
    if missing:
        raise HarnessError('no report for the PR: ' + ', '.join(missing))
    return found


def _check_security_review(target, reports, paths, work):
    """A PR that carries code needs the security review of that code:
    `security-review.md` in a report folder of one of its issues, not
    BLOCK, naming a commit whose declared paths equal the work branch's."""
    if not work:
        return  # _build_branch refuses: paths without a work branch
    work_ref = _resolve(target, work, 'the packet\'s work branch')

    def reviewed_equals(commit):
        if gitutil.run(target, 'rev-parse', '--verify', '--quiet',
                       f'{commit}^{{commit}}').returncode:
            return None
        return gitutil.run(target, 'diff', '--quiet', commit, work_ref,
                           '--', *paths).returncode == 0

    candidates = [folder / security.REVIEW_REPORT
                  for _, folder in sorted(reports.items())]
    present = [c for c in candidates if c.is_file()]
    security.check_review((present or candidates)[0], reviewed_equals)


def _resolve(target, branch, what):
    for ref in (branch, f'origin/{branch}'):
        if gitutil.run(target, 'rev-parse', '--verify', '--quiet',
                       f'{ref}^{{commit}}').returncode == 0:
            return ref
    raise HarnessError(f'{target}: no branch {branch!r} ({what})')


def _build_branch(root, solve, target, branch, base, found, reports, paths,
                  subject, lines, source=None):
    """Commits the deliverables on `branch`, built from `base` in a
    worktree; returns (commit, committed paths). The clone's own checkout
    is not touched; on failure the branch is restored."""
    base_ref = _resolve(target, base, 'github.pr.base')
    work_ref = None
    if paths:
        if not source:
            raise HarnessError('code paths are declared, but solve.json '
                               'output.work-branch is empty')
        work_ref = _resolve(target, source, 'the packet\'s work branch')
    previous = gitutil.run(target, 'rev-parse', '--verify', '--quiet',
                           f'refs/heads/{branch}').stdout.strip()
    tree = (root / WORKTREES / branch).resolve()
    if tree.exists():
        gitutil.run(target, 'worktree', 'remove', '--force', str(tree))
        shutil.rmtree(tree, ignore_errors=True)
    gitutil.run(target, 'worktree', 'prune')
    tree.parent.mkdir(parents=True, exist_ok=True)
    gitutil.git(target, 'worktree', 'add', '-q', '-B', branch, str(tree),
                base_ref)
    committed = []
    try:
        for issue in found:
            dest = report_folder(issue)
            shutil.copytree(reports[issue['number']], tree / dest,
                            dirs_exist_ok=True)
            committed.append(dest)
        for path in paths:
            gitutil.git(tree, 'checkout', work_ref, '--', path)
            committed.append(path)
        name, email = solve.git_identity
        commit = gitutil.commit(tree, subject, lines, committed, name, email,
                                scan_allow=solve.security_scan_allow)
    except Exception:
        gitutil.run(target, 'worktree', 'remove', '--force', str(tree))
        if previous:
            gitutil.run(target, 'branch', '-f', branch, previous)
        else:
            gitutil.run(target, 'branch', '-q', '-D', branch)
        raise
    gitutil.run(target, 'worktree', 'remove', '--force', str(tree))
    return commit, committed


def _evidence_line(solve, done, text, ids):
    from verification import ledger
    evidence = []
    for record_id in ids:
        record = ledger.find(solve, record_id) or {}
        evidence.append(f"{record_id} ({record.get('kind', '?')}: "
                        f"{record.get('subject', '?')})")
    return (f"- [{'x' if done else ' '}] {text}"
            + (f" - evidence: {'; '.join(evidence)}" if evidence else ''))


def _body(root, solve, github, found, info, whole):
    """The PR description: what it closes, each issue's items with their
    evidence, the deliverables; the whole-task PR adds the solve.json
    items."""
    repo = github['repo']
    lines = [f"Closes {repo}#{i['number']}" for i in found] + ['']
    cited = dod.cited(root)
    seen = set()
    for issue in found:
        mine = set(dod.issue_items(root, repo, issue['number']))
        seen |= mine
        lines += [f"## {issue['title']} ({repo}#{issue['number']})", '',
                  f"Report: `{report_folder(issue)}/{REPORT}`", '']
        lines += [_evidence_line(solve, done, text, ids)
                  for done, text, ids in cited if text in mine]
        lines.append('')
    if whole:
        rest = [(d, t, i) for d, t, i in cited if t not in seen]
        if rest:
            lines += ['## Definition of done (solve.json)', '']
            lines += [_evidence_line(solve, *item) for item in rest]
            lines.append('')
    harness = ' '.join(part for part in (
        info['harness_version'],
        f"(`{info['harness_commit']}`)" if info['harness_commit'] else '')
        if part)
    lines += ['## Deliverables', '']
    lines += [f'- `{path}`' for path in info['committed']]
    lines += ['', f"Session `{info['session']}`"
              + (f', harness {harness}' if harness else '')
              + '. Prepared by `tools/bin/harness pr prepare`; the lab '
              'record, ledger and provenance stay in the instance '
              f"(`{info['artefacts']}`, {info['files']} files)."]
    return '\n'.join(lines) + '\n'


def prepare(root, transport=None, issue=None, packet=None):
    """Commits the deliverables of the issues closed on a PR branch.

    Returns the record: {'branch', 'commit', 'body_file', 'artefacts', ...}.
    Refuses unless the definition of done of those issues holds, each has a
    report, and every required artefact is in the local session artifact.
    """
    root = Path(root)
    github = _issue_source(root)
    if github is None:
        raise HarnessError('harness pr needs solve.json github.issues')
    numbers, label, paths, source = _scope(github, issue, packet)
    whole = issue is None and packet is None
    _check_dod(root, github, numbers, whole, transport)
    solve = Solve.load(root)
    target = _check_target(solve, github)
    session_id = session.current(root).get('id') or ''
    if not session_id:
        raise HarnessError('no current session; start one first')
    synced = {i['number']: i for i in
              (util.read_json(root / issues.SNAPSHOT) or {}).get('issues', [])}
    absent = [n for n in numbers if n not in synced]
    if absent:
        raise HarnessError(', '.join(f"{github['repo']}#{n}" for n in absent)
                           + ' not in the last sync '
                           '(lab_record/dod-source.json)')
    found = [synced[n] for n in numbers]
    reports = _reports(root, numbers)
    pr_config = github.get('pr') or {}
    base = pr_config.get('base') or 'main'

    out, emitted = artifact.emit(solve, session_id,
                                 dest=root / LOCAL_ARTEFACTS / label,
                                 include_runs=False)
    required = pr_config.get('required') or list(DEFAULT_REQUIRED)
    missing = _missing(out, required)
    if missing:
        raise HarnessError('required artefacts missing from the session '
                           f'record ({out}): ' + ', '.join(missing))

    work = source or solve.output_work_branch
    if paths and pr_config.get('security-review', True):
        _check_security_review(target, reports, paths, work)

    if packet is not None:
        branch = f'packet-{packet}'
    else:
        branch = f"{label}-{re.sub(r'[^\w.-]', '-', session_id)[:12]}"
    title = _title(found, packet)
    refs = ', '.join(f"{github['repo']}#{n}" for n in numbers)
    commit, committed = _build_branch(
        root, solve, target, branch, base, found, reports, paths, title,
        [f'Closes {refs}', f'Deliverables only; session {session_id} stays '
         'in the instance.'],
        source=work)

    provenance = artifact.load_manifest(out)
    info = {'session': session_id, 'committed': committed,
            'artefacts': out.relative_to(root).as_posix(),
            'files': emitted['files'],
            'harness_version': provenance.get('harness_version', ''),
            'harness_commit': provenance.get('harness_git_commit', '')}
    body_file = root / PR_DIR / f'{label}.md'
    body_file.parent.mkdir(parents=True, exist_ok=True)
    body = _body(root, solve, github, found, info, whole)
    security.refuse(security.scan_text(body), 'PR body')
    body_file.write_text(body)
    record = {'status': 'prepared', 'repo': github['repo'],
              'issues': numbers, 'branch': branch, 'base': base,
              'packet': packet, 'target': str(target), 'commit': commit,
              'committed': committed, 'title': title, 'session': session_id,
              'artefacts': str(out), 'body_file': str(body_file),
              'prepared': util.utc_now()}
    util.write_json(root / record_path(issue, packet), record)
    labrecord.add_needs_human(
        root, f'git -C {target} push -u origin {branch}',
        f"then open the PR: https://github.com/{github['repo']}/compare/"
        f"{base}...{branch}?expand=1 with title \"{title}\" and the body in "
        f'{body_file}. It closes {refs}; the task is done when it is merged '
        '(tools/bin/harness pr status)')
    return record


def _usage(issue, packet):
    if packet is not None:
        return f' --packet {packet}'
    return f' --issue {issue}' if issue is not None else ''


def status(root, transport=None, issue=None, packet=None):
    """Asks GitHub where the prepared PR stands; updates and returns the
    record. Status: prepared (no PR yet), open, closed-unmerged,
    merged-not-closing, merged-issue-open, done."""
    root = Path(root)
    record = load(root, issue, packet)
    if not record:
        raise HarnessError('no PR prepared: run `tools/bin/harness pr '
                           f'prepare{_usage(issue, packet)}`')
    transport = transport or issues.http
    repo = record['repo']
    owner = repo.split('/')[0]
    try:
        pulls, _ = transport('GET', f'{issues.API}/repos/{repo}/pulls?head='
                             f"{owner}:{record['branch']}&state=all"
                             '&per_page=20')
        state = 'prepared'
        if pulls:
            pull = max(pulls, key=lambda p: p['number'])
            record.update(number=pull['number'], url=pull.get('html_url', ''))
            if not pull.get('merged_at'):
                state = 'open' if pull.get('state') == 'open' else \
                    'closed-unmerged'
            elif not all(re.search(CLOSING + rf'(?:{re.escape(repo)})?#{n}\b',
                                   pull.get('body') or '', re.I)
                         for n in record['issues']):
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
    util.write_json(root / record_path(issue, packet), record)
    return record


def _prepared(root, github):
    """(issue, packet) keys of every PR record that exists."""
    root = Path(root)
    keys = [(None, None)] if load(root) else []
    keys += [(n, None) for n in github['issues'] if load(root, n)]
    names = set(packets(github)) | {
        p.stem[len('packet-'):] for p in (root / PR_DIR).glob('packet-*.json')}
    keys += [(None, name) for name in sorted(names) if load(root, None, name)]
    return keys


def check_merged(root, transport=None):
    """Raises unless every issue of github.issues is closed by a merged PR
    (whole-task, issue or packet). No-op without solve.json github.issues."""
    github = _issue_source(root)
    if github is None:
        return None
    keys = _prepared(root, github)
    covered = {n for key in keys for n in load(root, *key)['issues']}
    missing = [n for n in github['issues'] if n not in covered]
    if missing:
        raise HarnessError(
            'the work is done only through PRs that close the issues: '
            'none prepared for ' + ', '.join(f'#{n}' for n in missing)
            + ' (`tools/bin/harness pr prepare [--issue N | --packet NAME]`, '
            'then the human pushes and opens it)')
    records = [status(root, transport, *key) for key in keys]
    for number in github['issues']:
        mine = [r for r in records if number in r['issues']]
        if not any(r['status'] == 'done' for r in mine):
            record = mine[0]
            where = record.get('url') or f"branch {record['branch']}"
            raise HarnessError(f'#{number}: its PR ({where}) is not merged '
                               'and closing the issue yet (status '
                               f"{record['status']}); the task is done when "
                               'it is')
    return records[0] if len(records) == 1 else records
