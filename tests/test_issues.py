"""The definition of done sourced from a GitHub milestone or project board."""
import json
import os
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from harness import HarnessError, dod, guard, issues
from tests import support

REPO = 'stibrew/icon-ocean-port'
RUN_BLOCK = ('Port the free-surface solver.\n\n```dod-evidence\n'
             '{"kind": "run", "exp": "omip_r2b4", "against": "baseline"}\n'
             '```\n')


def issue(number, title, body='', state='open', reason=None, labels=(),
          milestone=7, pull=False):
    data = {'number': number, 'title': title, 'body': body, 'state': state,
            'state_reason': reason, 'html_url': f'https://x/{number}',
            'labels': [{'name': n} for n in labels],
            'milestone': {'number': milestone, 'title': 'Ocean v1'}}
    if pull:
        data['pull_request'] = {'url': 'x'}
    return data


class FakeGitHub:
    """The GitHub API at the HTTP boundary: (method, url, body) -> data."""

    def __init__(self, issue_pages, board=None, fail=False):
        self.issue_pages = issue_pages
        self.board = board or []
        self.fail = fail
        self.calls = []

    def __call__(self, method, url, body=None):
        self.calls.append((method, url))
        if self.fail:
            raise OSError('network is unreachable')
        parsed = urlparse(url)
        if parsed.path.endswith('/milestones'):
            return [{'number': 7, 'title': 'Ocean v1'},
                    {'number': 8, 'title': 'Ocean v2'}], None
        if parsed.path.endswith('/issues'):
            query = parse_qs(parsed.query)
            assert query['milestone'] == ['7'] and query['state'] == ['all']
            page = int(query.get('page', ['1'])[0])
            more = page < len(self.issue_pages)
            link = (f'<{url.split("&page=")[0]}&page={page + 1}>; '
                    'rel="next"') if more else None
            return self.issue_pages[page - 1], link
        if parsed.path == '/graphql':
            nodes = [{'fieldValueByName': {'name': status},
                      'content': {**node, 'repository': {
                          'nameWithOwner': REPO}, 'stateReason': None,
                          'url': 'u', 'labels': {'nodes': []},
                          'milestone': {'number': 7, 'title': 'Ocean v1'}}}
                     for status, node in self.board]
            return {'data': {'repositoryOwner': {'projectV2': {
                'title': 'Board', 'items': {
                    'pageInfo': {'hasNextPage': False, 'endCursor': None},
                    'nodes': nodes}}}}}, None
        raise AssertionError(url)


class GitHubSourceTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.configure({'repo': REPO, 'milestone': 'Ocean v1'},
                       add_on=['solve.json add-on item'])

    def tearDown(self):
        support.remove(self.root)

    def configure(self, github, add_on=()):
        data = json.loads((self.root / 'solve.json').read_text())
        data['definition-of-done'] = list(add_on)
        data['definition-of-done-source'] = {'github': github}
        (self.root / 'solve.json').write_text(json.dumps(data))

    def sync(self, fake):
        return issues.sync(self.root, transport=fake)

    def test_milestone_issues_become_items(self):
        fake = FakeGitHub([
            [issue(12, 'Port the free-surface solver', RUN_BLOCK),
             issue(13, 'Not planned', state='closed', reason='not_planned'),
             issue(14, 'A pull request', pull=True)],
            [issue(15, 'Port the tracer advection', state='closed',
                   reason='completed'),
             issue(16, 'Out of scope', labels=['wontfix'])]])
        self.configure({'repo': REPO, 'milestone': 'Ocean v1',
                        'exclude-labels': ['wontfix']},
                       add_on=['solve.json add-on item'])
        self.sync(fake)
        specs = dod.item_specs(self.root)
        self.assertEqual([t for t, _ in specs], [
            'solve.json add-on item',
            f'{REPO}#12 Port the free-surface solver',
            f'{REPO}#15 Port the tracer advection'])
        self.assertEqual(specs[1][1], [{'kind': 'run', 'exp': 'omip_r2b4',
                                        'against': 'baseline'}])
        self.assertEqual(specs[2][1], [])

    def test_project_board_filtered_by_status_and_milestone(self):
        fake = FakeGitHub([[]], board=[
            ('Todo', {'number': 21, 'title': 'Halo exchange', 'body': '',
                      'state': 'OPEN'}),
            ("Won't do", {'number': 22, 'title': 'GPU-only path',
                          'body': '', 'state': 'OPEN'})])
        self.configure({'repo': REPO, 'project': {
            'owner': 'stibrew', 'number': 3,
            'status': ['Todo', 'In Progress', 'Done']}})
        with mock.patch.dict(os.environ, {'GH_TOKEN': '', 'GITHUB_TOKEN': ''}):
            with self.assertRaisesRegex(HarnessError, 'GH_TOKEN'):
                self.sync(fake)
        with mock.patch.dict(os.environ, {'GH_TOKEN': 'token'}):
            self.sync(fake)
        self.assertEqual(dod._items(self.root), [f'{REPO}#21 Halo exchange'])
        self.assertTrue(any(url.endswith('/graphql')
                            for _, url in fake.calls))

    def test_snapshot_records_provenance_and_is_evidence(self):
        self.sync(FakeGitHub([[issue(12, 'Solver')]]))
        snapshot = json.loads((self.root / issues.SNAPSHOT).read_text())
        self.assertEqual(snapshot['source']['github']['milestone'],
                         'Ocean v1')
        self.assertIn('fetched', snapshot)
        self.assertIsNotNone(guard.check_write(
            self.root, str(self.root / issues.SNAPSHOT), []))

    def test_dod_needs_a_snapshot_when_github_is_configured(self):
        with self.assertRaisesRegex(HarnessError, 'harness dod sync'):
            dod.item_specs(self.root)

    def test_task_complete_refetches_and_fails_closed(self):
        self.sync(FakeGitHub([[issue(12, 'Solver')]]))
        dod.write(self.root)
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace('- [ ]', '- [x]'))
        # A new issue lands in the milestone after the last sync.
        later = FakeGitHub([[issue(12, 'Solver'), issue(30, 'New work')]])
        with self.assertRaisesRegex(HarnessError, 'unticked'):
            dod.check_complete(self.root, transport=later)
        with self.assertRaisesRegex(HarnessError, 'cannot read'):
            dod.check_complete(self.root, transport=FakeGitHub([], fail=True))

    def test_retitled_issue_keeps_its_tick(self):
        self.sync(FakeGitHub([[issue(12, 'Solver')]]))
        dod.write(self.root)
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace(
            f'- [ ] {REPO}#12 Solver', f'- [x] {REPO}#12 Solver'))
        self.sync(FakeGitHub([[issue(12, 'Free-surface solver')]]))
        self.assertIn((True, f'{REPO}#12 Free-surface solver'),
                      dod.parse(self.root))

    def test_bad_evidence_block_names_the_issue(self):
        bad = 'x\n```dod-evidence\n{"kind": "nonsense"}\n```\n'
        with self.assertRaisesRegex(HarnessError, '#12'):
            self.sync(FakeGitHub([[issue(12, 'Solver', bad)]]))

    def test_unknown_milestone_is_an_error(self):
        self.configure({'repo': REPO, 'milestone': 'Nope'})
        with self.assertRaisesRegex(HarnessError, 'Nope'):
            self.sync(FakeGitHub([[]]))


if __name__ == '__main__':
    unittest.main()
