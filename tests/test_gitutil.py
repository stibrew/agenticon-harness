import unittest

from harness import HarnessError, gitutil
from tests import support


class CommitTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root(git=True)

    def tearDown(self):
        support.remove(self.root)

    def test_path_scoped_commit_with_identity(self):
        (self.root / 'a.txt').write_text('a\n')
        (self.root / 'b.txt').write_text('b\n')
        commit = gitutil.commit(self.root, 'Add a', ['one detail'],
                                ['a.txt'], 'Agent', 'agent@example.org')
        self.assertEqual(len(commit), 7)
        shown = gitutil.git(self.root, 'show', '--stat', '--format=%an <%ae>%n%B',
                            'HEAD')
        self.assertIn('Agent <agent@example.org>', shown)
        self.assertIn('Add a\n\none detail', shown)
        self.assertIn('a.txt', shown)
        self.assertNotIn('b.txt', shown)
        self.assertTrue(gitutil.is_dirty(self.root))

    def test_message_rules(self):
        (self.root / 'a.txt').write_text('a\n')
        for subject, lines in (('x' * 73, []), ('Ends with period.', []),
                               ('Ok', ['1', '2', '3']),
                               ('Ok', ['Co-Authored-By: someone'])):
            with self.subTest(subject=subject, lines=lines):
                with self.assertRaises(HarnessError):
                    gitutil.commit(self.root, subject, lines, ['a.txt'],
                                   'A', 'a@b')

    def test_identity_required(self):
        (self.root / 'a.txt').write_text('a\n')
        with self.assertRaises(HarnessError):
            gitutil.commit(self.root, 'Add a', [], ['a.txt'], '', '')
        with self.assertRaises(HarnessError):
            gitutil.commit(self.root, 'Add a', [], [], 'A', 'a@b')


if __name__ == '__main__':
    unittest.main()
