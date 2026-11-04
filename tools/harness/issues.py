"""The definition of done from GitHub: a milestone, a project board, or both.

solve.json:

  "definition-of-done-source": {"github": {
      "repo": "owner/name",
      "milestone": "Ocean v1",                  title or number
      "project": {"owner": "owner", "number": 3,
                  "status": ["Todo", "In Progress", "Done"],
                  "status-field": "Status"},
      "exclude-labels": ["wontfix"]}}

With a milestone, its issues (open and closed) are the items; with a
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
re-reads GitHub and fails closed when it cannot. The harness never writes to
GitHub: closing issues is the human's call.

Access: GH_TOKEN or GITHUB_TOKEN (a fine-grained token with read access to
issues and projects); a public repository's milestone works without one, a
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
    """The github block of solve.json definition-of-done-source, or None."""
    block = solve.get('definition-of-done-source', default={}) or {}
    github = block.get('github') if isinstance(block, dict) else None
    if not github:
        return None
    if not isinstance(github, dict) or not re.fullmatch(
            r'[\w.-]+/[\w.-]+', str(github.get('repo', ''))):
        raise HarnessError('definition-of-done-source.github needs "repo": '
                           '"owner/name"')
    if not github.get('milestone') and not github.get('project'):
        raise HarnessError('definition-of-done-source.github needs a '
                           '"milestone", a "project", or both')
    return github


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
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response), response.headers.get('Link')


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
                'milestone': number})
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
                'status': status})
        if not items['pageInfo']['hasNextPage']:
            return found
        cursor = items['pageInfo']['endCursor']


def fetch(github, transport=None):
    """The issues the source names, in a stable order."""
    transport = transport or http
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


def to_item(found):
    """The definition-of-done item of one issue (raises on a bad block)."""
    from harness import dod  # local: dod imports this module
    text = f"{found['repo']}#{found['number']} {found['title']}"
    block = EVIDENCE_BLOCK.search(found['body'])
    if not block:
        return text
    try:
        evidence = json.loads(block.group(1))
    except ValueError as e:
        raise HarnessError(f"{found['repo']}#{found['number']}: the "
                           f'dod-evidence block is not JSON ({e})') from e
    item = {'item': text, 'evidence': evidence}
    try:
        dod.validate(item)
    except HarnessError as e:
        raise HarnessError(f"{found['repo']}#{found['number']}: {e}") from e
    return item


def sync(root, transport=None):
    """Re-reads GitHub, writes the snapshot and refreshes dod.md; returns
    the items, or None when no GitHub source is configured."""
    from harness import dod
    solve = Solve.load(root)
    github = source(solve)
    if github is None:
        return None
    items = [to_item(found) for found in fetch(github, transport)]
    util.write_json(Path(root) / SNAPSHOT, {
        'source': {'github': github}, 'fetched': util.utc_now(),
        'items': items})
    dod.write(root)
    return items


def snapshot_items(root):
    """The GitHub items of the last sync; raises when a source is
    configured and no snapshot exists. [] without a source."""
    github = source(Solve.load(root))
    if github is None:
        return []
    data = util.read_json(Path(root) / SNAPSHOT)
    if not data or data.get('source', {}).get('github') != github:
        raise HarnessError('solve.json takes the definition of done from '
                           'GitHub, and lab_record/dod-source.json is missing '
                           'or from another source: run `tools/bin/harness '
                           'dod sync`')
    return data.get('items', [])


def key(text):
    """'owner/name#N' for a GitHub item text, else the text itself."""
    match = KEY.match(text)
    return match.group(1) if match else text
