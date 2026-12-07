"""Secret shapes, guardrail paths and the review report check."""
import tempfile
import unittest
from pathlib import Path

from harness import HarnessError, cli, gitutil, security
from tests import support

# Built at run time so this file holds no secret-shaped line itself.
FAKES = {
    'GitHub token': 'ghp_' + 'a1B2' * 9,
    'GitHub fine-grained token': 'github_pat_' + '11AB_cd' * 6,
    'GitLab token': 'glpat-' + 'x9Y8-z7W6' * 3,
    'API key (sk-)': 'sk-' + 'proj-' + 'Q1w2E3r4' * 4,
    'Hugging Face token': 'hf_' + 'AbCdEfGh' * 5,
    'Google API key': 'AIza' + 'Sy0123456' * 3 + 'abcdefgh',
    'AWS access key id': 'AKIA' + 'IOSFODNN7EXAMPLE',
    'Slack token': 'xoxb-' + '1234567890-abcdef',
    'private key': '-----BEGIN OPENSSH ' + 'PRIVATE KEY-----',
    'credential assignment': 'DB_PASSWORD = "' + 'correct-horse-9' + '"',
}


class SecretScanTest(unittest.TestCase):

    def test_every_pattern_has_a_fake_that_it_finds(self):
        self.assertEqual(sorted(FAKES),
                         sorted(name for name, _ in security.SECRET_PATTERNS))
        for name, fake in FAKES.items():
            with self.subTest(pattern=name):
                self.assertIn((2, name),
                              security.scan_text(f'first line\n{fake}\n'))

    def test_references_and_prose_are_not_secrets(self):
        clean = ('"apiKey": "{env:HARNESS_OPENCODE_API_KEY}"\n'
                 'token = os.environ["GH_TOKEN"]\n'
                 'password: "${DB_PASSWORD}"\n'
                 'api_key = "<your key here>"\n'
                 'Keys start with sk-, ghp_ or AKIA.\n'
                 'next_token = "end_of_statement"\n'
                 "CHARACTER(len=*), PARAMETER :: secret = "
                 "'vertical_diffusion'\n"
                 'task-force-1 asked for the skill-router-and-the-rest\n')
        self.assertEqual(security.scan_text(clean), [])

    def test_diff_reports_added_lines_at_their_new_line_number(self):
        fake = FAKES['GitHub token']
        diff = ('diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n'
                '@@ -3,2 +3,3 @@\n context\n'
                f'-old = "{fake}"\n+a = 1\n+t = "{fake}"\n')
        self.assertEqual(security.scan_diff(diff),
                         [('x.py', 5, 'GitHub token')])

    def test_the_human_allow_list_skips_paths_by_glob(self):
        diff = ('+++ b/src/parser/tokens.f90\n@@ -0,0 +1 @@\n'
                f"+x = '{FAKES['GitLab token']}'\n")
        self.assertEqual(len(security.scan_diff(diff)), 1)
        self.assertEqual(security.scan_diff(diff, ('src/parser/*',)), [])
        self.assertEqual(len(security.scan_diff(diff, ('docs/*',))), 1)

    def test_guardrail_paths(self):
        self.assertEqual(
            security.guardrails_touched(
                ['tools/harness/policy.py', 'tools/harness/pr.py',
                 'agents/verifier.md', '.opencode/opencode.json',
                 'skills/git/SKILL.md']),
            ['.opencode/opencode.json', 'agents/verifier.md',
             'tools/harness/policy.py'])
        self.assertEqual(
            security.guardrails_touched(['tools/harness/drift.py',
                                         'docs/security.md', 'docs/x.md']),
            ['docs/security.md', 'tools/harness/drift.py'])
        for path in security.GUARDRAIL_PATHS:
            with self.subTest(path=path):
                self.assertTrue((support.REPO / path).exists())

    def test_reference_and_agent_point_at_the_one_list(self):
        for rel in ('skills/programming-style-guide/references/'
                    'security-review.md', 'agents/security-reviewer.md'):
            with self.subTest(file=rel):
                self.assertIn('harness security scan',
                              (support.REPO / rel).read_text())


class ReviewReportTest(unittest.TestCase):

    def check(self, text, same=True):
        with tempfile.TemporaryDirectory() as folder:
            report = Path(folder) / security.REVIEW_REPORT
            report.write_text(text)
            security.check_review(report, lambda commit: same)

    def test_pass_and_fix_clear_the_reviewed_code(self):
        self.check('Reviewed: main...work at abc1234\nVerdict: PASS\n')
        self.check('Reviewed: main...work at abc1234\nVerdict: FIX\n')

    def test_block_missing_lines_and_stale_reviews_refuse(self):
        for text, same, message in (
                ('Reviewed: x at abc1234\nVerdict: BLOCK\n', True, 'BLOCK'),
                ('Reviewed: x at abc1234\nlooks fine\n', True, 'Verdict'),
                ('Verdict: PASS\n', True, 'Reviewed'),
                ('Reviewed: x at abc1234\nVerdict: PASS\n', False,
                 'changed since'),
                ('Reviewed: x at abc1234\nVerdict: PASS\n', None,
                 'not in the target')):
            with self.subTest(message=message):
                with self.assertRaisesRegex(HarnessError, message):
                    self.check(text, same)


class ScanCommandTest(unittest.TestCase):

    def test_scan_covers_staged_lines_and_rejects_options(self):
        root = support.make_root(git=True)
        try:
            (root / 'notes.md').write_text('k: ' + FAKES['GitLab token'])
            self.assertEqual(
                gitutil.added_secrets(root),
                [])  # untracked: not in `git diff HEAD` until staged
            gitutil.git(root, 'add', 'notes.md')
            self.assertEqual(gitutil.added_secrets(root),
                             [('notes.md', 1, 'GitLab token')])
            with self.assertRaises(HarnessError):
                gitutil.added_secrets(root, '--output=/tmp/x')
        finally:
            support.remove(root)


class IssueTextTest(unittest.TestCase):

    def test_issue_text_with_a_secret_is_not_posted(self):
        with self.assertRaisesRegex(HarnessError, 'issue text refused'):
            cli.harness_issue(['comment', '12', '--body',
                               'the key is ' + FAKES['GitHub token']])


if __name__ == '__main__':
    unittest.main()
