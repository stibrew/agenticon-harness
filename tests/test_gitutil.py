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


class TargetCommitTest(unittest.TestCase):
    """Code in output.target-repo is committed on output.work-branch."""

    def setUp(self):
        import json
        import subprocess
        import tempfile
        from pathlib import Path
        from harness import config
        self.root = support.make_root(git=True)
        self.target = Path(tempfile.mkdtemp(prefix='harness-target-'))
        self.git = lambda *a: subprocess.run(
            ['git', '-C', str(self.target), *a], check=True,
            capture_output=True, text=True).stdout
        self.git('init', '-q', '-b', 'main')
        (self.target / 'README.md').write_text('board\n')
        self.git('add', 'README.md')
        self.git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q',
                 '-m', 'init')
        data = json.loads((self.root / 'solve.json').read_text())
        data['output'] = {'target-repo': str(self.target),
                          'work-branch': 'ocean-port'}
        (self.root / 'solve.json').write_text(json.dumps(data))
        real_load = config.Solve.load
        for p in (mock.patch.object(cli, 'ROOT', self.root),
                  mock.patch.object(config.Solve, 'load',
                                    classmethod(lambda cls, root=None:
                                                real_load(self.root)))):
            p.start()
            self.addCleanup(p.stop)
        session.start(self.root, 's1')
        code = self.target / 'target_ocean_model'
        code.mkdir()
        (code / 'CMakeLists.txt').write_text('project(ocean)\n')

    def tearDown(self):
        support.remove(self.root)
        support.remove(self.target)

    def test_refused_off_the_work_branch(self):
        # The harness never creates or switches the work branch.
        with self.assertRaisesRegex(HarnessError, 'ocean-port'):
            cli.harness_commit(['--repo', 'target', '-m', 'Add skeleton',
                                'target_ocean_model'])

    def test_commits_on_the_work_branch_not_as_checkpoint(self):
        self.git('switch', '-q', '-c', 'ocean-port')
        self.assertEqual(cli.harness_commit(
            ['--repo', 'target', '-m', 'Add skeleton',
             'target_ocean_model']), 0)
        files = self.git('ls-tree', '-r', '--name-only', 'ocean-port')
        self.assertIn('target_ocean_model/CMakeLists.txt', files)
        self.assertIn('Test Agent', self.git('log', '-1', '--format=%an'))
        self.assertFalse(session.checkpoint_committed(self.root))

    def test_refused_without_a_work_branch(self):
        import json
        data = json.loads((self.root / 'solve.json').read_text())
        del data['output']['work-branch']
        (self.root / 'solve.json').write_text(json.dumps(data))
        with self.assertRaisesRegex(HarnessError, 'work-branch'):
            cli.harness_commit(['--repo', 'target', '-m', 'Add skeleton',
                                'target_ocean_model'])


if __name__ == '__main__':
    unittest.main()
