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


MILESTONE = 'sprint-1-port-the-core'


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
                    'labels': [], 'milestone': {
                        'number': 3, 'title': 'Sprint 1: Port the core'}}, None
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
        for number in (12, 13):
            self.write_report(number)

    def tearDown(self):
        self.patch.stop()
        support.remove(self.root)
        support.remove(self.target)

    def configure(self, output=None, **github):
        data = json.loads((self.root / 'solve.json').read_text())
        data['github'] = {'repo': REPO, 'issues': [12], **github}
        data['output'] = {'target-repo': str(self.target), **(output or {})}
        data['definition-of-done'] = []
        (self.root / 'solve.json').write_text(json.dumps(data))

    def write_report(self, number):
        folder = self.root / pr.REPORTS_DIR / f'issue-{number}'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'report.md').write_text(f'# Report #{number}\n')
        (folder / 'notes.md').write_text('notes\n')

    def tick(self, text):
        path = self.root / dod.DOD
        path.write_text(path.read_text().replace(
            f'- [ ] {text}', f'- [x] {text} (evidence: V-1)'))

    def finish_dod(self, *more):
        ledger = self.root / 'lab_record' / 'verify' / 'ledger.jsonl'
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps({
            'id': 'V-1', 'kind': 'compare', 'subject': 'ref/solver vs cxx',
            'passed': True, 'canonical': True}) + '\n')
        dod.write(self.root)
        self.tick(f'{REPO}#12: Port the solver')
        for text in more:
            self.tick(text)

    def work_branch(self):
        """ocean-port, ahead of main by code and by an unrelated file."""
        git(self.target, 'switch', '-q', '-c', 'ocean-port')
        code = self.target / 'target_ocean_model'
        code.mkdir()
        (code / 'main.cpp').write_text('int\n')
        (self.target / 'scratch.txt').write_text('not a deliverable\n')
        git(self.target, 'add', 'target_ocean_model', 'scratch.txt')
        git(self.target, '-c', 'user.name=t', '-c', 'user.email=t@t',
            'commit', '-q', '-m', 'code')
        self.write_security_review(12, 'ocean-port')

    def write_security_review(self, number, ref, verdict='PASS'):
        commit = git(self.target, 'rev-parse', '--short', ref).strip()
        folder = self.root / pr.REPORTS_DIR / f'issue-{number}'
        (folder / 'security-review.md').write_text(
            f'Reviewed: main...{ref} at {commit}\nVerdict: {verdict}\n')

    def merge(self, branch, number, closes):
        self.github.pulls.append({
            'head': f'stibrew:{branch}', 'number': number, 'state': 'closed',
            'merged_at': '2026-11-05T10:00:00Z', 'html_url': f'u/{number}',
            'body': '\n'.join(f'Closes {REPO}#{n}' for n in closes)})

    def test_prepare_refuses_until_the_definition_of_done_holds(self):
        with self.assertRaisesRegex(HarnessError, 'unticked'):
            pr.prepare(self.root)

    def test_prepare_commits_deliverables_only(self):
        # Ruling 2026-11-09 (PRs #56/#57): the report folder goes to the
        # issue repo; the lab record, ledger and provenance stay local.
        self.finish_dod()
        info = pr.prepare(self.root)
        branch = info['branch']
        self.assertTrue(branch.startswith('issue-12-'))
        self.assertEqual(git(self.target, 'branch', '--show-current').strip(),
                         'main')
        files = git(self.target, 'ls-tree', '-r', '--name-only',
                    branch).split()
        self.assertEqual(sorted(files), [
            'README.md', f'{MILESTONE}/issue-12/notes.md',
            f'{MILESTONE}/issue-12/report.md'])
        message = git(self.target, 'log', '-1', '--format=%an|%B', branch)
        self.assertIn('Test Agent|', message)
        self.assertIn(f'Closes {REPO}#12', message)
        body = Path(info['body_file']).read_text()
        self.assertIn(f'Closes {REPO}#12', body)
        self.assertIn('V-1', body)
        local = self.root / 'workspace' / 'output' / 'artefacts' / 'issue-12'
        for part in ('lab_record/dod.md', 'lab_record/verify/ledger.jsonl',
                     'provenance.json', 'deliverables/reports/issue-12/'
                     'report.md'):
            self.assertTrue((local / part).is_file(), part)
        # The local artefacts are not copied into themselves.
        self.assertFalse((local / 'deliverables' / 'artefacts').exists())
        self.assertFalse((local / 'lab_record' / 'runs').exists())
        self.assertFalse(list(self.target.glob('harness-artifacts')))
        state = (self.root / 'lab_record' / 'STATE.md').read_text()
        self.assertIn(f'git -C {self.target} push -u origin {branch}', state)
        self.assertEqual(pr.load(self.root)['status'], 'prepared')

    def test_prepare_refuses_without_the_report(self):
        self.finish_dod()
        support.remove(self.root / pr.REPORTS_DIR / 'issue-12')
        with self.assertRaisesRegex(HarnessError,
                                    'reports/issue-12/report.md'):
            pr.prepare(self.root)
        self.assertNotIn('issue-12-', git(self.target, 'branch'))

    def test_prepare_builds_from_the_base_with_declared_code(self):
        # The PR starts from main, carries the declared code paths as they
        # are on the work branch, and nothing else of it; the clone stays
        # on the work branch.
        self.configure(output={'work-branch': 'ocean-port'},
                       pr={'paths': ['target_ocean_model']})
        self.work_branch()
        self.finish_dod()
        info = pr.prepare(self.root)
        files = git(self.target, 'ls-tree', '-r', '--name-only',
                    info['branch'])
        self.assertIn('target_ocean_model/main.cpp', files)
        self.assertNotIn('scratch.txt', files)
        self.assertEqual(
            git(self.target, 'rev-parse', f"{info['branch']}~1").strip(),
            git(self.target, 'rev-parse', 'main').strip())
        self.assertEqual(git(self.target, 'branch', '--show-current').strip(),
                         'ocean-port')
        self.assertFalse((self.root / pr.WORKTREES / info['branch']).exists())
        state = (self.root / 'lab_record' / 'STATE.md').read_text()
        self.assertIn(f"compare/main...{info['branch']}", state)

    def test_code_needs_a_current_security_review(self):
        self.configure(output={'work-branch': 'ocean-port'},
                       pr={'paths': ['target_ocean_model']})
        self.work_branch()
        self.finish_dod()
        report = (self.root / pr.REPORTS_DIR / 'issue-12'
                  / 'security-review.md')
        passing = report.read_text()
        report.unlink()
        with self.assertRaisesRegex(HarnessError, 'security-reviewer'):
            pr.prepare(self.root)
        self.write_security_review(12, 'ocean-port', verdict='BLOCK')
        with self.assertRaisesRegex(HarnessError, 'verdict BLOCK'):
            pr.prepare(self.root)
        report.write_text('Reviewed: main...ocean-port\nVerdict: PASS\n')
        with self.assertRaisesRegex(HarnessError, 'Reviewed: <range> at'):
            pr.prepare(self.root)
        # The review of main says nothing about the code on ocean-port.
        self.write_security_review(12, 'main')
        with self.assertRaisesRegex(HarnessError, 'changed since'):
            pr.prepare(self.root)
        report.write_text(passing)
        files = git(self.target, 'ls-tree', '-r', '--name-only',
                    pr.prepare(self.root)['branch'])
        self.assertIn('issue-12/security-review.md', files)

    def test_the_human_can_turn_the_security_review_off(self):
        self.configure(output={'work-branch': 'ocean-port'},
                       pr={'paths': ['target_ocean_model'],
                           'security-review': False})
        self.work_branch()
        (self.root / pr.REPORTS_DIR / 'issue-12'
         / 'security-review.md').unlink()
        self.finish_dod()
        pr.prepare(self.root)

    def test_required_artefacts(self):
        self.configure(pr={'required': ['deliverables/extra.md']})
        self.finish_dod()
        with self.assertRaisesRegex(HarnessError, 'deliverables/extra.md'):
            pr.prepare(self.root)
        extra = self.root / 'workspace' / 'output' / 'extra.md'
        extra.write_text('# Extra\n')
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
        self.assertNotIn('#13', Path(info['body_file']).read_text())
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

    def configure_packets(self):
        self.configure(issues=[12, 13], output={'work-branch': 'ocean-port'},
                       packets={'p1': {'issues': [12, 13],
                                       'paths': ['target_ocean_model']},
                                'solo': {'issues': [12]},
                                'halo': {'issues': [13]}})
        self.work_branch()
        issues.sync(self.root)

    def test_packet_closes_its_issues_with_their_deliverables(self):
        self.configure_packets()
        self.finish_dod()
        with self.assertRaisesRegex(HarnessError, '#13 unticked'):
            pr.prepare(self.root, packet='p1')
        self.tick(f'{REPO}#13: Port the halo exchange')
        info = pr.prepare(self.root, packet='p1')
        self.assertEqual(info['branch'], 'packet-p1')
        files = git(self.target, 'ls-tree', '-r', '--name-only',
                    'packet-p1').split()
        self.assertEqual(sorted(files), [
            'README.md', 'issue-13/notes.md', 'issue-13/report.md',
            f'{MILESTONE}/issue-12/notes.md',
            f'{MILESTONE}/issue-12/report.md',
            f'{MILESTONE}/issue-12/security-review.md',
            'target_ocean_model/main.cpp'])
        self.assertEqual(git(self.target, 'branch', '--show-current').strip(),
                         'ocean-port')
        body = Path(info['body_file']).read_text()
        for number in (12, 13):
            self.assertIn(f'Closes {REPO}#{number}', body)
        self.assertIn(f'- [x] {REPO}#13: Port the halo exchange', body)
        self.assertEqual(pr.load(self.root, packet='p1')['issues'], [12, 13])
        self.assertTrue((self.root / 'workspace' / 'output' / 'artefacts' /
                         'packet-p1' / 'provenance.json').is_file())
        # A second prepare rebuilds the branch from the base.
        self.assertEqual(pr.prepare(self.root, packet='p1')['branch'],
                         'packet-p1')
        self.assertEqual(git(self.target, 'rev-list', '--count',
                             'packet-p1').strip(), '2')

    def test_packets_take_code_from_their_own_work_branch(self):
        # Checkpoint 2 code lives on its own work branch so it never reaches
        # a checkpoint 1 packet built from ocean-port.
        self.configure(issues=[12, 13], output={'work-branch': 'ocean-port'},
                       packets={'p1': {'issues': [12],
                                       'paths': ['target_ocean_model']},
                                'cp2': {'issues': [13],
                                        'paths': ['target_ocean_model'],
                                        'branch': 'ocean-port-cp2',
                                        'checkout': str(self.root / 'cp2')}})
        self.work_branch()
        git(self.target, 'worktree', 'add', '-q', '-b', 'ocean-port-cp2',
            str(self.root / 'cp2'), 'ocean-port')
        (self.root / 'cp2' / 'target_ocean_model' / 'swm.cpp').write_text('x')
        git(self.root / 'cp2', 'add', 'target_ocean_model/swm.cpp')
        git(self.root / 'cp2', '-c', 'user.name=t', '-c', 'user.email=t@t',
            'commit', '-q', '-m', 'cp2 code')
        issues.sync(self.root)
        self.write_security_review(13, 'ocean-port-cp2')
        self.finish_dod()
        self.tick(f'{REPO}#13: Port the halo exchange')
        p1 = git(self.target, 'ls-tree', '-r', '--name-only',
                 pr.prepare(self.root, packet='p1')['branch'])
        cp2 = git(self.target, 'ls-tree', '-r', '--name-only',
                  pr.prepare(self.root, packet='cp2')['branch'])
        self.assertNotIn('target_ocean_model/swm.cpp', p1)
        self.assertIn('target_ocean_model/swm.cpp', cp2)
        from harness.config import Solve
        solve = Solve.load(self.root)
        self.assertEqual(solve.work_checkout('ocean-port-cp2'),
                         ('ocean-port-cp2', self.root / 'cp2'))
        with self.assertRaisesRegex(HarnessError, 'not output.work-branch'):
            solve.work_checkout('elsewhere')

    def test_packet_must_be_declared(self):
        self.configure_packets()
        self.finish_dod()
        with self.assertRaisesRegex(HarnessError, 'not in solve.json'):
            pr.prepare(self.root, packet='nope')
        with self.assertRaisesRegex(HarnessError, 'exclusive'):
            pr.prepare(self.root, issue=12, packet='solo')
        self.configure(issues=[12], packets={'odd': {'issues': [12, 99]}})
        with self.assertRaisesRegex(HarnessError, '#99 not in solve.json'):
            pr.prepare(self.root, packet='odd')

    def test_task_complete_with_packets(self):
        self.configure_packets()
        self.finish_dod(f'{REPO}#13: Port the halo exchange')
        solo = pr.prepare(self.root, packet='solo')['branch']
        self.merge(solo, 41, [12])
        self.github.issue_state = 'closed'
        with self.assertRaisesRegex(HarnessError, 'none prepared for #13'):
            pr.check_merged(self.root)
        halo = pr.prepare(self.root, packet='halo')['branch']
        with self.assertRaisesRegex(HarnessError, '#13: its PR'):
            pr.check_merged(self.root)
        self.assertEqual(pr.status(self.root, packet='halo')['status'],
                         'prepared')
        self.merge(halo, 42, [13])
        self.github.issue13_state = 'closed'
        records = pr.check_merged(self.root)
        self.assertEqual([r['status'] for r in records], ['done', 'done'])

    def test_pr_record_is_evidence(self):
        from harness import guard
        self.assertIsNotNone(guard.check_write(
            self.root, str(self.root / pr.RECORD), []))


if __name__ == '__main__':
    unittest.main()
