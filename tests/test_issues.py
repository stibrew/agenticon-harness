"""The definition of done sourced from a GitHub milestone or project board."""
import json
import os
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

from harness import HarnessError, dod, guard, issues, session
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


ISSUE_12 = ('Port the free-surface solver to C++.\n\n'
            '- [ ] Port `solve_free_surface_eq_ab` '
            '<!-- dod-evidence: {"kind": "compare", '
            '"subject": "*/savepoints/free_surface*"} -->\n'
            '- [x] Savepoints captured from the Fortran build\n'
            '* [ ] Unit tests for every ported routine\n\n'
            '```dod-evidence\n'
            '{"kind": "run", "exp": "omip_r2b4", "against": "baseline"}\n'
            '```\n')


class FakeIssues:
    """GET /repos/<repo>/issues/<n> at the HTTP boundary."""

    def __init__(self, found, fail=False):
        self.found = found
        self.fail = fail

    def __call__(self, method, url, body=None):
        if self.fail:
            raise OSError('network is unreachable')
        number = int(urlparse(url).path.rsplit('/', 1)[1])
        if number not in self.found:
            raise issues.NotFound(url)
        return self.found[number], None


class IssueTaskTest(unittest.TestCase):
    """solve.json github.issues: the issue is the session's task."""

    def setUp(self):
        self.root = support.make_root()
        data = json.loads((self.root / 'solve.json').read_text())
        data['github'] = {'repo': REPO, 'issues': [12, 15]}
        data['definition-of-done'] = ['solve.json add-on item']
        (self.root / 'solve.json').write_text(json.dumps(data))
        self.fake = FakeIssues({
            12: issue(12, 'Free-surface solver', ISSUE_12),
            15: issue(15, 'Tracer advection', 'No checklist here.',
                      state='closed', reason='completed')})

    def tearDown(self):
        support.remove(self.root)

    def test_checklist_lines_become_items(self):
        issues.sync(self.root, transport=self.fake)
        specs = dod.item_specs(self.root)
        self.assertEqual([t for t, _ in specs], [
            'solve.json add-on item',
            f'{REPO}#12 Free-surface solver',
            f'{REPO}#12: Port `solve_free_surface_eq_ab`',
            f'{REPO}#12: Savepoints captured from the Fortran build',
            f'{REPO}#12: Unit tests for every ported routine',
            f'{REPO}#15 Tracer advection'])
        self.assertEqual(specs[1][1], [{'kind': 'run', 'exp': 'omip_r2b4',
                                        'against': 'baseline'}])
        self.assertEqual(specs[2][1], [{
            'kind': 'compare', 'subject': '*/savepoints/free_surface*'}])
        self.assertEqual(specs[3][1], [])
        # A box ticked on GitHub is not ticked here: evidence decides.
        self.assertFalse(any(done for done, _ in dod.parse(self.root)))

    def test_issue_without_checklist_or_block_is_one_item(self):
        issues.sync(self.root, transport=self.fake)
        self.assertIn((f'{REPO}#15 Tracer advection', []),
                      dod.item_specs(self.root))

    def test_session_start_shows_the_issue_as_the_task(self):
        with mock.patch.object(issues, 'http', self.fake):
            text = session.start(self.root, 's1')
        self.assertIn(f'work on {REPO}#12 Free-surface solver', text)
        self.assertIn('https://x/12', text)
        self.assertIn('Port the free-surface solver to C++.', text)
        self.assertIn(f'{REPO}#15 Tracer advection', text)
        self.assertIn('closed on GitHub', text)

    def test_session_start_falls_back_to_the_snapshot(self):
        issues.sync(self.root, transport=self.fake)
        with mock.patch.object(issues, 'http', FakeIssues({}, fail=True)):
            text = session.start(self.root, 's1')
        self.assertIn('cannot read', text)
        self.assertIn(f'work on {REPO}#12 Free-surface solver', text)

    def test_missing_issue_or_pull_request_is_an_error(self):
        for found, number in (({12: issue(12, 'x')}, 15),
                              ({12: issue(12, 'x'),
                                15: issue(15, 'y', pull=True)}, 15)):
            with self.subTest(number=number):
                with self.assertRaisesRegex(HarnessError, f'#{number}'):
                    issues.sync(self.root, transport=FakeIssues(found))

    def test_issues_and_milestone_together_are_an_error(self):
        data = json.loads((self.root / 'solve.json').read_text())
        data['github']['milestone'] = 'Ocean v1'
        (self.root / 'solve.json').write_text(json.dumps(data))
        with self.assertRaisesRegex(HarnessError, 'either'):
            issues.sync(self.root, transport=self.fake)

    def test_a_single_issue_number_is_accepted(self):
        data = json.loads((self.root / 'solve.json').read_text())
        data['github']['issues'] = 12
        (self.root / 'solve.json').write_text(json.dumps(data))
        issues.sync(self.root, transport=self.fake)
        self.assertNotIn(f'{REPO}#15 Tracer advection', dod._items(self.root))


class FakeCommentApi:
    """POST /repos/<repo>/issues/<n>/comments at the HTTP boundary."""

    def __init__(self):
        self.calls = []

    def __call__(self, method, url, body=None):
        self.calls.append((method, urlparse(url).path, body))
        return {'html_url': 'https://x/12#issuecomment-1'}, None


class IssueCommentTest(unittest.TestCase):
    """harness issue comment: the agent's one write to an issue."""

    def setUp(self):
        self.root = support.make_root()
        data = json.loads((self.root / 'solve.json').read_text())
        data['github'] = {'repo': REPO, 'issues': [12, 15]}
        (self.root / 'solve.json').write_text(json.dumps(data))
        self.api = FakeCommentApi()

    def tearDown(self):
        support.remove(self.root)

    def test_comment_posts_the_body_and_returns_its_url(self):
        url = issues.comment(self.root, 12, 'Ready to close.\n',
                             transport=self.api)
        self.assertEqual(url, 'https://x/12#issuecomment-1')
        self.assertEqual(self.api.calls, [
            ('POST', f'/repos/{REPO}/issues/12/comments',
             {'body': 'Ready to close.'})])

    def test_issue_outside_github_issues_is_refused(self):
        with self.assertRaisesRegex(HarnessError, '#99'):
            issues.comment(self.root, 99, 'x', transport=self.api)
        self.assertEqual(self.api.calls, [])

    def test_empty_body_is_refused(self):
        with self.assertRaisesRegex(HarnessError, 'empty'):
            issues.comment(self.root, 12, '  \n', transport=self.api)
        self.assertEqual(self.api.calls, [])
