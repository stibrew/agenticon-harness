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

    def test_commit_refuses_a_staged_secret_without_printing_it(self):
        key = 'sk-' + 'ant-api03-' + 'A1b2C3d4' * 5
        (self.root / 'conf.py').write_text(f'x = 1\nKEY = "{key}"\n')
        with self.assertRaises(HarnessError) as caught:
            gitutil.commit(self.root, 'Add conf', [], ['conf.py'], 'A', 'a@b')
        self.assertIn('conf.py:2 (API key (sk-))', str(caught.exception))
        self.assertNotIn(key, str(caught.exception))
        self.assertEqual(gitutil.git(self.root, 'log', '--oneline', '--',
                                     'conf.py'), '')
        (self.root / 'conf.py').write_text(
            "x = 1\nKEY = os.environ['MODEL_KEY']\n")
        gitutil.commit(self.root, 'Add conf', [], ['conf.py'], 'A', 'a@b')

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


class HarnessCommitTest(unittest.TestCase):
    """Commits in the harness repo are path-scoped; any number per session."""

    def setUp(self):
        self.root = support.make_root(git=True)
        from harness import config
        real_load = config.Solve.load
        for p in (mock.patch.object(cli, 'ROOT', self.root),
                  mock.patch.object(config.Solve, 'load',
                                    classmethod(lambda cls, root=None:
                                                real_load(self.root)))):
            p.start()
            self.addCleanup(p.stop)
        session.start(self.root, 's1')
        (self.root / 'x.txt').write_text('x\n')

    def tearDown(self):
        support.remove(self.root)

    def test_two_commits_in_a_session(self):
        self.assertEqual(cli.harness_commit(['-m', 'First', 'x.txt']), 0)
        (self.root / 'x.txt').write_text('y\n')
        self.assertEqual(cli.harness_commit(['-m', 'Second', 'x.txt']), 0)

    def test_icon_commit_needs_an_icon_tree(self):
        with self.assertRaises(HarnessError):
            cli.harness_commit(['--repo', 'icon', '-m', 'x', 'y'])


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

    def test_commits_on_the_work_branch(self):
        self.git('switch', '-q', '-c', 'ocean-port')
        self.assertEqual(cli.harness_commit(
            ['--repo', 'target', '-m', 'Add skeleton',
             'target_ocean_model']), 0)
        files = self.git('ls-tree', '-r', '--name-only', 'ocean-port')
        self.assertIn('target_ocean_model/CMakeLists.txt', files)
        self.assertIn('Test Agent', self.git('log', '-1', '--format=%an'))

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
