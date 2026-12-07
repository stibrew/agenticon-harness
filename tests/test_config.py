import json
import unittest

from harness import HarnessError
from harness.config import Solve
from tests import support


class PathsTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()

    def tearDown(self):
        support.remove(self.root)

    def load(self, icon):
        (self.root / 'solve.json').write_text(json.dumps({
            'name': 'x', 'icon': icon, 'tmp': {'path': './workspace/tmp'},
            'run': {'path': './lab_record/'}}))
        return Solve.load(self.root)

    def test_relative_paths_resolve_against_root(self):
        solve = self.load({'source-dir': './workspace/repo/icon',
                           'build-dir': 'workspace/runtime/build'})
        self.assertEqual(solve.icon_source_dir,
                         self.root / 'workspace' / 'repo' / 'icon')
        self.assertEqual(solve.build_root,
                         self.root / 'workspace' / 'runtime' / 'build')
        self.assertEqual(solve.icon_env_dir, solve.build_root / 'baseline')
        self.assertEqual(solve.tmp_dir, self.root / 'workspace' / 'tmp')
        self.assertEqual(solve.run_root, self.root / 'lab_record')

    def test_tmp_is_a_path_with_a_default(self):
        (self.root / 'solve.json').write_text(json.dumps({'name': 'x'}))
        self.assertEqual(Solve.load(self.root).tmp_dir,
                         self.root / 'workspace' / 'tmp')
        (self.root / 'solve.json').write_text(json.dumps(
            {'name': 'x', 'tmp': '/scratch/agent'}))
        self.assertEqual(str(Solve.load(self.root).tmp_dir), '/scratch/agent')

    def test_task_complete_empties_only_scratch_inside_the_harness(self):
        from harness import session
        inside = self.root / 'workspace' / 'tmp'
        inside.mkdir(parents=True, exist_ok=True)
        (inside / 'a.txt').write_text('x')
        (self.root / 'solve.json').write_text(json.dumps({'name': 'x'}))
        session.clean_tmp(self.root)
        self.assertFalse((inside / 'a.txt').exists())
        outside = support.make_root()
        self.addCleanup(support.remove, outside)
        (outside / 'keep.txt').write_text('x')
        (self.root / 'solve.json').write_text(json.dumps(
            {'name': 'x', 'tmp': str(outside)}))
        session.clean_tmp(self.root)
        self.assertTrue((outside / 'keep.txt').exists())

    def test_default_env_dir_is_icon_experiments(self):
        solve = self.load({'source-dir': '/abs/icon'})
        self.assertEqual(str(solve.icon_env_dir), '/abs/icon/experiments')
        with self.assertRaises(HarnessError):
            solve.env_dir('capture')
        solve = self.load({})
        self.assertIsNone(solve.icon_env_dir)
        with self.assertRaises(HarnessError):
            solve.require_icon()

    def test_named_environments(self):
        # A capture build next to the reference is another named directory;
        # the default stays icon.env until solve.json says otherwise.
        from harness import icon
        solve = self.load({'source-dir': '/abs/icon', 'build-dir': './b',
                           'env': 'ref'})
        root = self.root / 'b'
        self.assertEqual(solve.icon_env_dir, root / 'ref')
        self.assertEqual(solve.env_dir('capture-hooks'),
                         root / 'capture-hooks')
        (root / 'ref').mkdir(parents=True)
        self.assertEqual(solve.env_names(), ['ref'])
        self.assertEqual(icon.env_dir_for(solve, 'ref'), root / 'ref')
        with self.assertRaisesRegex(HarnessError, 'have: ref'):
            icon.env_dir_for(solve, 'capture-hooks')
        for bad in ('../x', 'a/b', ''):
            if bad:
                with self.assertRaises(HarnessError):
                    solve.env_dir(bad)

    def test_machine_profile(self):
        solve = self.load({'machine': 'gb10'})
        self.assertEqual(solve.machine_profile['kinds'], ['gpu', 'cpu'])
        self.assertTrue(solve.machine_profile['legacy'])
        solve = self.load({})
        self.assertEqual(solve.icon_machine, 'generic')
        self.assertEqual(solve.machine_profile['kinds'], ['cpu'])
        self.assertFalse(solve.machine_profile['gpu'])
        solve = self.load({'machine': 'nowhere'})
        with self.assertRaisesRegex(HarnessError, 'have gb10, generic'):
            solve.machine_dir

    def test_member_options_are_fixed_at_the_first_build(self):
        from harness import icon, util
        env = self.root / 'member'
        given = {'fcflags': '-Mnofma -Mnovect', 'cflags': '',
                 'configure_args': ['--disable-ocean']}
        first = icon.build_options(env, given)
        self.assertEqual(first, {'fcflags': '-Mnofma -Mnovect',
                                 'configure_args': ['--disable-ocean']})
        util.write_json(icon.build_options_path(env), first)
        # A rebuild without options keeps them; other options are refused.
        self.assertEqual(icon.build_options(env, {}), first)
        self.assertEqual(icon.build_options(env, given), first)
        with self.assertRaisesRegex(HarnessError, 'another environment'):
            icon.build_options(env, {'fcflags': '-O3'})


if __name__ == '__main__':
    unittest.main()
