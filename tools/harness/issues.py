"""The task and its definition of done from GitHub issues.

The usual form names the issue(s) a session works on:

  "github": {"repo": "owner/name", "issues": [12]}       (or "issues": 12)

The issue is the task: session start prints its title, state, URL and body.
Its checklist is the definition of done: every `- [ ] text` line of the
body is an item `owner/name#12: text`, with structured evidence from an
HTML comment on the line (`<!-- dod-evidence: {"kind": "run", ...} -->`).
A fenced dod-evidence block (below) adds the item `owner/name#12 title`,
the evidence for the issue as a whole; an issue with neither checklist nor
block is that one item. A box ticked on GitHub is not ticked in dod.md:
ledger evidence decides.

Instead of issues, a whole milestone or project board can be the
definition of done (one or more items per issue, as above):

  "github": {
      "repo": "owner/name",
      "milestone": "Ocean v1",                  title or number
      "project": {"owner": "owner", "number": 3,
                  "status": ["Todo", "In Progress", "Done"],
                  "status-field": "Status"},
      "exclude-labels": ["wontfix"]}

`issues` and `milestone`/`project` are exclusive. The 0.4.0 location
`definition-of-done-source.github` is still read. With a milestone, its issues (open and closed) are the items; with a
project, the board's issues whose status is listed (all if no list); with
both, the board's issues that are also in the milestone. Pull requests,
issues closed as not planned and issues with an excluded label are skipped.
solve.json `definition-of-done` items still apply, as an add-on, first.

Each issue is an item `owner/name#N title`. A fenced block in the issue
body gives it structured evidence (harness.dod requirements):

  ```dod-evidence
  {"kind": "run", "exp": "omip_r2b4", "against": "baseline"}
  ```

`harness dod sync` writes lab_record/dod-source.json (evidence: only the CLI
writes it, so an agent cannot drop an issue from the list). Closing the task
re-reads GitHub and fails closed when it cannot. The one write to an issue
is a comment (`harness issue comment`) on an issue of the configured source:
ruling requests, proposals for the human, results with ledger ids. State,
title, body and labels stay the human's: closing issues is the human's call.

Access: GH_TOKEN or GITHUB_TOKEN (a fine-grained token with read access to
issues and projects; write access to issues for comments); a public repository's milestone works without one, a
project board never does.
"""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from harness import HarnessError, util
from harness.config import LAB_RECORD_DIR, Solve

SNAPSHOT = Path(LAB_RECORD_DIR) / 'dod-source.json'
API = os.environ.get('HARNESS_GITHUB_API', 'https://api.github.com')
EVIDENCE_BLOCK = re.compile(r'```dod-evidence\s*\n(.*?)\n```', re.S)
KEY = re.compile(r'^(\S+#\d+)\s')
PAGE = 100

_BOARD_QUERY = '''
query($login: String!, $number: Int!, $cursor: String, $field: String!) {
  repositoryOwner(login: $login) {
    ... on ProjectV2Owner {
      projectV2(number: $number) {
        title
        items(first: 100, after: $cursor) {
          pageInfo { hasNextPage endCursor }
          nodes {
            fieldValueByName(name: $field) {
              ... on ProjectV2ItemFieldSingleSelectValue { name }
            }
            content {
              ... on Issue {
                number title body state stateReason url
                repository { nameWithOwner }
                milestone { number title }
                labels(first: 50) { nodes { name } }
              }
            }
          }
        }
      }
    }
  }
}'''


def source(solve):
    """The solve.json github block (normalised), or None."""
    github = solve.get('github', default=None)
    if not github:
        block = solve.get('definition-of-done-source', default={}) or {}
        github = block.get('github') if isinstance(block, dict) else None
    if not github:
        return None
    if not isinstance(github, dict) or not re.fullmatch(
            r'[\w.-]+/[\w.-]+', str(github.get('repo', ''))):
        raise HarnessError('definition-of-done-source.github needs "repo": '
                           '"owner/name"')
    named = github.get('issues')
    if named is not None:
        if github.get('milestone') or github.get('project'):
            raise HarnessError('solve.json github: give either "issues" or '
                               '"milestone"/"project", not both')
        numbers = named if isinstance(named, list) else [named]
        if not numbers or not all(isinstance(n, int) and n > 0
                                  for n in numbers):
            raise HarnessError('solve.json github.issues: an issue number or '
                               'a list of them')
        return {**github, 'issues': numbers}
    if not github.get('milestone') and not github.get('project'):
        raise HarnessError('solve.json github needs "issues", a '
                           '"milestone", a "project", or both of the last two')
    return github


SCOPE_KEYS = ('repo', 'issues', 'milestone', 'project', 'exclude-labels')


def scope(github):
    """The part of the github block that decides which issues are read."""
    return {k: github[k] for k in SCOPE_KEYS if k in github}


class NotFound(Exception):
    """The API answered 404: no such issue, milestone or repository."""


def _token():
    return os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN') or ''


def http(method, url, body=None):
    """(parsed JSON, Link header) of one GitHub API call."""
    headers = {'Accept': 'application/vnd.github+json',
               'X-GitHub-Api-Version': '2022-11-28',
               'User-Agent': 'agenticon-harness'}
    if _token():
        headers['Authorization'] = f'Bearer {_token()}'
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers,
                                     method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response), response.headers.get('Link')
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NotFound(url) from e
        raise


def _next_link(link):
    match = re.search(r'<([^>]+)>;\s*rel="next"', link or '')
    return match.group(1) if match else None


def _milestone_number(github, transport):
    wanted = str(github['milestone'])
    if wanted.isdigit():
        return int(wanted)
    url = f"{API}/repos/{github['repo']}/milestones?state=all&per_page={PAGE}"
    while url:
        data, link = transport('GET', url)
        for milestone in data:
            if milestone.get('title') == wanted:
                return milestone['number']
        url = _next_link(link)
    raise HarnessError(f"milestone {wanted!r} not found in {github['repo']}")


def _milestone_issues(github, transport):
    number = _milestone_number(github, transport)
    url = (f"{API}/repos/{github['repo']}/issues?milestone={number}"
           f'&state=all&per_page={PAGE}&page=1')
    found = []
    while url:
        data, link = transport('GET', url)
        for raw in data:
            if 'pull_request' in raw:
                continue
            found.append({
                'repo': github['repo'], 'number': raw['number'],
                'title': raw.get('title', ''), 'body': raw.get('body') or '',
                'state': raw.get('state', ''),
                'reason': raw.get('state_reason') or '',
                'url': raw.get('html_url', ''),
                'labels': [label['name'] for label in raw.get('labels', [])],
                'milestone': number,
                'milestone_title': (raw.get('milestone') or {}).get(
                    'title', '')})
        url = _next_link(link)
    return found, number


def _board_issues(github, transport):
    board = github['project']
    if not _token():
        raise HarnessError('a project board needs GH_TOKEN or GITHUB_TOKEN')
    found, cursor = [], None
    while True:
        data, _ = transport('POST', f'{API}/graphql', {
            'query': _BOARD_QUERY,
            'variables': {'login': board['owner'],
                          'number': int(board['number']), 'cursor': cursor,
                          'field': board.get('status-field', 'Status')}})
        if data.get('errors'):
            raise HarnessError(f'project board query failed: '
                               f"{data['errors'][0].get('message')}")
        project = ((data.get('data') or {}).get('repositoryOwner') or {}
                   ).get('projectV2')
        if not project:
            raise HarnessError(f"project {board['owner']}/{board['number']} "
                               'not found (or the token cannot read it)')
        items = project['items']
        for node in items['nodes']:
            content = node.get('content') or {}
            if 'number' not in content:  # a draft or a pull request
                continue
            status = (node.get('fieldValueByName') or {}).get('name', '')
            found.append({
                'repo': content['repository']['nameWithOwner'],
                'number': content['number'], 'title': content['title'],
                'body': content.get('body') or '',
                'state': content.get('state', '').lower(),
                'reason': (content.get('stateReason') or '').lower(),
                'url': content.get('url', ''),
                'labels': [n['name'] for n in
                           (content.get('labels') or {}).get('nodes', [])],
                'milestone': (content.get('milestone') or {}).get('number'),
                'milestone_title': (content.get('milestone') or {}).get(
                    'title', ''),
                'status': status})
        if not items['pageInfo']['hasNextPage']:
            return found
        cursor = items['pageInfo']['endCursor']


def _named_issues(github, transport):
    found = []
    for number in github['issues']:
        where = f"{github['repo']}#{number}"
        try:
            raw, _ = transport(
                'GET', f"{API}/repos/{github['repo']}/issues/{number}")
        except NotFound as e:
            raise HarnessError(f'{where} not found (or the token cannot read '
                               'it)') from e
        if 'pull_request' in raw:
            raise HarnessError(f'{where} is a pull request, not an issue')
        found.append({
            'repo': github['repo'], 'number': raw['number'],
            'title': raw.get('title', ''), 'body': raw.get('body') or '',
            'state': raw.get('state', ''),
            'reason': raw.get('state_reason') or '',
            'url': raw.get('html_url', ''),
            'labels': [label['name'] for label in raw.get('labels', [])],
            'milestone': (raw.get('milestone') or {}).get('number'),
            'milestone_title': (raw.get('milestone') or {}).get('title', '')})
    return found


def fetch(github, transport=None):
    """The issues the source names: the named ones in the order given,
    otherwise the milestone's or board's in a stable order."""
    transport = transport or http
    if github.get('issues'):
        try:
            return _named_issues(github, transport)
        except (OSError, urllib.error.URLError, ValueError, KeyError) as e:
            raise HarnessError(f'cannot read the GitHub issues: {e!r}') from e
    try:
        milestone = None
        if github.get('milestone'):
            found, milestone = _milestone_issues(github, transport)
        if github.get('project'):
            board = _board_issues(github, transport)
            statuses = github['project'].get('status')
            if statuses:
                board = [i for i in board if i['status'] in statuses]
            if milestone is not None:
                board = [i for i in board if i['milestone'] == milestone]
            found = board
    except (OSError, urllib.error.URLError, ValueError, KeyError) as e:
        raise HarnessError(f'cannot read the GitHub definition-of-done '
                           f'source: {e!r}') from e
    excluded = set(github.get('exclude-labels') or [])
    kept = [i for i in found if i['reason'] != 'not_planned'
            and not excluded & set(i['labels'])]
    return sorted(kept, key=lambda i: (i['repo'], i['number']))


CHECKLIST = re.compile(r'^\s*[-*+]\s+\[[ xX]\]\s+(.+?)\s*$', re.M)
FENCE = re.compile(r'```.*?```', re.S)
INLINE_EVIDENCE = re.compile(r'<!--\s*dod-evidence:\s*(.*?)\s*-->', re.S)


def _evidence(found, raw):
    """Parsed evidence JSON from an issue, with the issue in the error."""
    try:
        return json.loads(raw)
    except ValueError as e:
        raise HarnessError(f"{found['repo']}#{found['number']}: dod-evidence "
                           f'is not JSON ({e})') from e


def to_items(found):
    """The definition-of-done items of one issue (raises on bad evidence)."""
    from harness import dod  # local: dod imports this module
    ref = f"{found['repo']}#{found['number']}"
    items = []
    block = EVIDENCE_BLOCK.search(found['body'])
    checklist = CHECKLIST.findall(FENCE.sub('', found['body']))
    if block or not checklist:
        items.append({'item': f"{ref} {found['title']}",
                      'evidence': _evidence(found, block.group(1))
                      if block else []})
    for line in checklist:
        inline = INLINE_EVIDENCE.search(line)
        text = INLINE_EVIDENCE.sub('', line).strip()
        items.append({'item': f'{ref}: {text}',
                      'evidence': _evidence(found, inline.group(1))
                      if inline else []})
    out = []
    for item in items:
        try:
            dod.validate(item)
        except HarnessError as e:
            raise HarnessError(f'{ref}: {e}') from e
        out.append(item if item['evidence'] else item['item'])
    return out


def sync(root, transport=None):
    """Re-reads GitHub, writes the snapshot and refreshes dod.md; returns
    the items, or None when no GitHub source is configured."""
    from harness import dod
    solve = Solve.load(root)
    github = source(solve)
    if github is None:
        return None
    found = fetch(github, transport)
    items = [item for issue in found for item in to_items(issue)]
    util.write_json(Path(root) / SNAPSHOT, {
        'source': {'github': scope(github)}, 'fetched': util.utc_now(),
        'items': items,
        'issues': [{**{k: i[k] for k in ('repo', 'number', 'title',
                                         'state', 'reason', 'url', 'body')},
                    'milestone_title': i.get('milestone_title', '')}
                   for i in found]})
    dod.write(root)
    return items


def snapshot_items(root):
    """The GitHub items of the last sync; raises when a source is
    configured and no snapshot exists. [] without a source."""
    github = source(Solve.load(root))
    if github is None:
        return []
    data = util.read_json(Path(root) / SNAPSHOT)
    if not data or data.get('source', {}).get('github') != scope(github):
        raise HarnessError('solve.json takes work from GitHub, and '
                           'lab_record/dod-source.json is missing or from '
                           'another source: run `tools/bin/harness dod sync`')
    return data.get('items', [])


def _source_numbers(root, github):
    if github.get('issues'):
        return set(github['issues'])
    data = util.read_json(Path(root) / SNAPSHOT) or {}
    return {i['number'] for i in data.get('issues', [])
            if i.get('repo', github['repo']) == github['repo']}


def comment(root, number, body, transport=None):
    """Posts a comment on an issue of the GitHub source; returns its URL."""
    github = source(Solve.load(root))
    if github is None:
        raise HarnessError('solve.json has no github block: no issue to '
                           'comment on')
    if number not in _source_numbers(root, github):
        raise HarnessError(f"{github['repo']}#{number} is not an issue of "
                           'solve.json github (or of its last sync)')
    text = body.strip()
    if not text:
        raise HarnessError('the comment body is empty')
    data, _ = (transport or http)(
        'POST', f"{API}/repos/{github['repo']}/issues/{number}/comments",
        {'body': text})
    return data['html_url']


def key(text):
    """'owner/name#N' for a GitHub item text, else the text itself."""
    match = KEY.match(text)
    return match.group(1) if match else text


BODY_LINES = 60


def task_lines(root, transport=None):
    """Session-start lines for a GitHub source: sync, then print the named
    issues as the task (from the snapshot if GitHub cannot be read)."""
    try:
        github = source(Solve.load(root))
    except HarnessError as e:
        return [f'[agenticon] {e}']
    if github is None:
        return []
    lines = []
    try:
        sync(root, transport=transport)
    except HarnessError as e:
        lines.append(f'[agenticon] {e}; showing the last sync')
    data = util.read_json(Path(root) / SNAPSHOT) or {}
    if data.get('source', {}).get('github') != scope(github):
        return lines + ['[agenticon] no GitHub snapshot: run '
                        '`tools/bin/harness dod sync`']
    if not github.get('issues'):
        where = (f"milestone {github['milestone']!r}"
                 if github.get('milestone') else 'the project board')
        return lines + [f"[agenticon] definition of done: {len(data['items'])}"
                        f" item(s) from {where} of {github['repo']} (fetched "
                        f"{data.get('fetched')})"]
    for issue in data.get('issues', []):
        state = issue['state']
        if state == 'closed':
            state = f"closed on GitHub: {issue['reason'] or 'closed'}"
        lines.append(f"[agenticon] work on {issue['repo']}#{issue['number']} "
                     f"{issue['title']} ({state}) {issue['url']}")
        body = issue['body'].strip().splitlines()
        lines.extend(f'    {line}' for line in body[:BODY_LINES])
        if len(body) > BODY_LINES:
            lines.append(f'    ... ({len(body) - BODY_LINES} more lines on '
                         'GitHub)')
    lines.append('[agenticon] the issue checklist is the definition of done '
                 '(lab_record/dod.md); write plan.md from the issue if it '
                 'does not cover it yet. Do not close or edit the issue.')
    return lines
