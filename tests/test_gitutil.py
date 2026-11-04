import unittest
from unittest import mock

from harness import HarnessError, cli, gitutil, session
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


class CheckpointCommitTest(unittest.TestCase):
    """One checkpoint commit per session in the harness repo."""

    def setUp(self):
        self.root = support.make_root(git=True)
        from harness import config
        real_load = config.Solve.load
        self._patches = [
            mock.patch.object(cli, 'ROOT', self.root),
            mock.patch.object(config.Solve, 'load',
                              classmethod(lambda cls, root=None:
                                          real_load(self.root)))]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)
        session.start(self.root, 's1')
        (self.root / 'x.txt').write_text('x\n')

    def tearDown(self):
        support.remove(self.root)

    def test_second_commit_in_a_session_is_refused(self):
        self.assertEqual(cli.harness_commit(['-m', 'First', 'x.txt']), 0)
        self.assertTrue(session.checkpoint_committed(self.root))
        with self.assertRaises(HarnessError):
            cli.harness_commit(['-m', 'Second', 'x.txt'])
        # --force splits one deliberately.
        (self.root / 'x.txt').write_text('y\n')
        self.assertEqual(cli.harness_commit(['--force', '-m', 'Second',
                                             'x.txt']), 0)

    def test_icon_commit_is_not_a_session_checkpoint(self):
        # --repo icon needs an ICON tree; without one it fails on require, so
        # the point here is only that the session marker is not set by it.
        before = session.checkpoint_committed(self.root)
        with self.assertRaises(HarnessError):
            cli.harness_commit(['--repo', 'icon', '-m', 'x', 'y'])
        self.assertEqual(session.checkpoint_committed(self.root), before)


if __name__ == '__main__':
    unittest.main()
