"""The issue is done only through a merged PR that closes it (harness pr)."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from harness import HarnessError, dod, issues, pr, session
from tests import support

REPO = 'stibrew/icon-ocean-port'
BODY = ('Port the free-surface solver.\n\n- [ ] Port the solver '
        '<!-- dod-evidence: {"kind": "compare", "subject": "*solver*"} -->\n')


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True,
                          capture_output=True, text=True).stdout


class FakeGitHub:
    """Issues and pull requests at the HTTP boundary."""

    def __init__(self):
        self.issue_state = 'open'
        self.issue13_state = 'open'
        self.pulls = []

    def __call__(self, method, url, body=None):
        parsed = urlparse(url)
        if parsed.path.endswith('/issues/12'):
            return {'number': 12, 'title': 'Free-surface solver',
                    'body': BODY, 'state': self.issue_state,
                    'state_reason': 'completed' if self.issue_state ==
                    'closed' else None, 'html_url': 'https://x/12',
                    'labels': [], 'milestone': None}, None
        if parsed.path.endswith('/issues/13'):
            return {'number': 13, 'title': 'Halo exchange',
                    'body': '- [ ] Port the halo exchange\n',
                    'state': self.issue13_state, 'state_reason': None,
                    'html_url': 'https://x/13', 'labels': [],
                    'milestone': None}, None
        if parsed.path.endswith('/pulls'):
            query = parse_qs(parsed.query)
            head = query['head'][0]
            return [p for p in self.pulls if p['head'] == head], None
        raise AssertionError(url)


class PullRequestTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(git=True)
        self.target = Path(tempfile.mkdtemp(prefix='harness-target-'))
        git(self.target, 'init', '-q', '-b', 'main')
        (self.target / 'README.md').write_text('port\n')
        git(self.target, 'add', 'README.md')
        git(self.target, '-c', 'user.name=t', '-c', 'user.email=t@t',
            'commit', '-q', '-m', 'init')
        git(self.target, 'remote', 'add', 'origin',
            f'git@github.com:{REPO}.git')
        self.configure()
        (self.root / 'lab_record' / 'plan.md').write_text(
            '# Plan\n\n### Task 1: Port the solver\n- [x] port\n')
        self.github = FakeGitHub()
        self.patch = mock.patch.object(issues, 'http', self.github)
        self.patch.start()
        session.start(self.root, 'sess-0001')

    def tearDown(self):
        self.patch.stop()
        support.remove(self.root)
        support.remove(self.target)

    def configure(self, **github):
        data = json.loads((self.root / 'solve.json').read_text())
        data['github'] = {'repo': REPO, 'issues': [12], **github}
        data['output'] = {'target-repo': str(self.target)}
        data['definition-of-done'] = []
        (self.root / 'solve.json').write_text(json.dumps(data))

    def finish_dod(self):
        ledger = self.root / 'lab_record' / 'verify' / 'ledger.jsonl'
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps({
            'id': 'V-1', 'kind': 'compare', 'subject': 'ref/solver vs cxx',
            'passed': True, 'canonical': True}) + '\n')
        dod.write(self.root)
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace(
            f'- [ ] {REPO}#12: Port the solver',
            f'- [x] {REPO}#12: Port the solver (evidence: V-1)'))

    def test_prepare_refuses_until_the_definition_of_done_holds(self):
        with self.assertRaisesRegex(HarnessError, 'unticked'):
            pr.prepare(self.root)

    def test_prepare_commits_the_session_on_a_branch(self):
        self.finish_dod()
        info = pr.prepare(self.root)
        branch = info['branch']
        self.assertTrue(branch.startswith('issue-12-'))
        # The clone is left on its own branch, unchanged.
        self.assertEqual(git(self.target, 'branch', '--show-current').strip(),
                         'main')
        files = git(self.target, 'ls-tree', '-r', '--name-only', branch)
        for part in ('lab_record/dod.md', 'lab_record/log.md',
                     'lab_record/verify/ledger.jsonl', 'provenance.json'):
            self.assertIn(f'sess-0001/{part}', files)
        message = git(self.target, 'log', '-1', '--format=%an|%B', branch)
        self.assertIn('Test Agent|', message)
        self.assertIn(f'Closes {REPO}#12', message)
        body = Path(info['body_file']).read_text()
        self.assertIn(f'Closes {REPO}#12', body)
        self.assertIn('V-1', body)
        state = (self.root / 'lab_record' / 'STATE.md').read_text()
        self.assertIn(f'git -C {self.target} push -u origin {branch}', state)
        self.assertEqual(pr.load(self.root)['status'], 'prepared')


    def test_prepare_builds_on_the_work_branch(self):
        # Code committed on the work branch reaches the PR with the record,
        # and the PR is opened against the repository's base branch.
        data = json.loads((self.root / 'solve.json').read_text())
        data['output']['work-branch'] = 'ocean-port'
        (self.root / 'solve.json').write_text(json.dumps(data))
        git(self.target, 'switch', '-q', '-c', 'ocean-port')
        (self.target / 'target_ocean_model').mkdir()
        (self.target / 'target_ocean_model' / 'main.cpp').write_text('int\n')
        git(self.target, 'add', 'target_ocean_model')
        git(self.target, '-c', 'user.name=t', '-c', 'user.email=t@t',
            'commit', '-q', '-m', 'code')
        self.finish_dod()
        info = pr.prepare(self.root)
        files = git(self.target, 'ls-tree', '-r', '--name-only',
                    info['branch'])
        self.assertIn('target_ocean_model/main.cpp', files)
        self.assertIn('sess-0001/lab_record/dod.md', files)
        self.assertEqual(git(self.target, 'branch', '--show-current').strip(),
                         'ocean-port')
        state = (self.root / 'lab_record' / 'STATE.md').read_text()
        self.assertIn(f"compare/main...{info['branch']}", state)

    def test_required_artefacts(self):
        self.configure(pr={'required': ['deliverables/report.md']})
        self.finish_dod()
        with self.assertRaisesRegex(HarnessError, 'deliverables/report.md'):
            pr.prepare(self.root)
        report = self.root / 'workspace' / 'output' / 'report.md'
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text('# Report\n')
        self.assertIn('branch', pr.prepare(self.root))

    def test_target_must_be_the_issue_repo_and_clean(self):
        self.finish_dod()
        git(self.target, 'remote', 'set-url', 'origin',
            'https://github.com/someone/else.git')
        with self.assertRaisesRegex(HarnessError, 'origin'):
            pr.prepare(self.root)
        git(self.target, 'remote', 'set-url', 'origin',
            f'https://github.com/{REPO}')
        (self.target / 'README.md').write_text('edited\n')
        with self.assertRaisesRegex(HarnessError, 'uncommitted'):
            pr.prepare(self.root)

    def test_status_follows_the_pull_request_to_merge(self):
        self.finish_dod()
        branch = pr.prepare(self.root)['branch']
        self.assertEqual(pr.status(self.root)['status'], 'prepared')
        pull = {'head': f'stibrew:{branch}', 'number': 41, 'state': 'open',
                'merged_at': None, 'html_url': 'https://x/pull/41',
                'body': f'Closes {REPO}#12'}
        self.github.pulls.append(pull)
        self.assertEqual(pr.status(self.root)['status'], 'open')
        pull.update(state='closed', merged_at='2026-11-05T10:00:00Z')
        # Merged, but the issue is still open: not done.
        self.assertEqual(pr.status(self.root)['status'], 'merged-issue-open')
        self.github.issue_state = 'closed'
        result = pr.status(self.root)
        self.assertEqual((result['status'], result['number']), ('done', 41))

    def test_a_pr_that_does_not_close_the_issue_is_not_done(self):
        self.finish_dod()
        branch = pr.prepare(self.root)['branch']
        self.github.pulls.append({
            'head': f'stibrew:{branch}', 'number': 41, 'state': 'closed',
            'merged_at': '2026-11-05T10:00:00Z', 'html_url': 'u',
            'body': 'Edited away the closing keyword'})
        self.github.issue_state = 'closed'
        self.assertEqual(pr.status(self.root)['status'], 'merged-not-closing')

    def test_task_complete_waits_for_the_merge(self):
        self.finish_dod()
        with self.assertRaisesRegex(HarnessError, 'harness pr prepare'):
            session.end(self.root, 'done', task_complete=True)
        branch = pr.prepare(self.root)['branch']
        with self.assertRaisesRegex(HarnessError, 'not merged'):
            session.end(self.root, 'done', task_complete=True)
        self.github.pulls.append({
            'head': f'stibrew:{branch}', 'number': 41, 'state': 'closed',
            'merged_at': '2026-11-05T10:00:00Z', 'html_url': 'u',
            'body': f'Closes {REPO}#12'})
        self.github.issue_state = 'closed'
        session.end(self.root, 'done', task_complete=True)

    def test_one_pr_per_finished_issue(self):
        # Feedback 0.8.0: #16 finished while 48 other items were open could
        # not get its PR. --issue checks that issue's items only.
        self.configure(issues=[12, 13])
        issues.sync(self.root)
        self.finish_dod()
        with self.assertRaisesRegex(HarnessError, 'unticked'):
            pr.prepare(self.root)
        with self.assertRaisesRegex(HarnessError, '#13 unticked'):
            pr.prepare(self.root, issue=13)
        info = pr.prepare(self.root, issue=12)
        self.assertTrue(info['branch'].startswith('issue-12-'))
        message = git(self.target, 'log', '-1', '--format=%B', info['branch'])
        self.assertIn(f'Closes {REPO}#12', message)
        self.assertNotIn('#13', message)
        self.assertNotIn('#13', Path(info['body_file']).read_text()
                         .split('## Definition of done')[0])
        self.assertIsNone(pr.load(self.root))
        self.assertEqual(pr.load(self.root, 12)['issues'], [12])
        with self.assertRaisesRegex(HarnessError, 'not in solve.json'):
            pr.prepare(self.root, issue=99)

    def test_task_complete_with_one_pr_per_issue(self):
        self.configure(issues=[12, 13])
        issues.sync(self.root)
        self.finish_dod()
        branch = pr.prepare(self.root, issue=12)['branch']
        self.github.pulls.append({
            'head': f'stibrew:{branch}', 'number': 41, 'state': 'closed',
            'merged_at': '2026-11-05T10:00:00Z', 'html_url': 'u',
            'body': f'Closes {REPO}#12'})
        self.github.issue_state = 'closed'
        with self.assertRaisesRegex(HarnessError, 'none prepared for #13'):
            pr.check_merged(self.root)
        self.assertEqual(pr.status(self.root, issue=12)['status'], 'done')

    def test_pr_record_is_evidence(self):
        from harness import guard
        self.assertIsNotNone(guard.check_write(
            self.root, str(self.root / pr.RECORD), []))


if __name__ == '__main__':
    unittest.main()
