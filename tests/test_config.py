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
        self.assertEqual(solve.icon_env_dir,
                         self.root / 'workspace' / 'runtime' / 'build')
        self.assertEqual(solve.tmp_dir, self.root / 'workspace' / 'tmp')
        self.assertEqual(solve.run_root, self.root / 'lab_record')
        self.assertIsNone(solve.build_series_root)
        self.assertEqual(solve.next_env_dir(), solve.icon_env_dir)

    def test_default_env_dir_is_icon_experiments(self):
        solve = self.load({'source-dir': '/abs/icon'})
        self.assertEqual(str(solve.icon_env_dir), '/abs/icon/experiments')
        solve = self.load({})
        self.assertIsNone(solve.icon_env_dir)
        with self.assertRaises(HarnessError):
            solve.require_icon()

    def test_build_series(self):
        solve = self.load({'source-dir': '/abs/icon',
                           'build-dir': './workspace/runtime/build/{series}'})
        series = self.root / 'workspace' / 'runtime' / 'build'
        self.assertEqual(solve.build_series_root, series)
        self.assertEqual(solve.icon_env_dir, series / 'baseline')
        self.assertEqual(solve.next_env_dir(), series / 'baseline')
        (series / 'baseline').mkdir(parents=True)
        self.assertEqual(solve.icon_env_dir, series / 'baseline')
        self.assertEqual(solve.next_env_dir(), series / 'increment_build1')
        (series / 'increment_build1').mkdir()
        (series / 'increment_build2').mkdir()
        (series / 'unrelated').mkdir()
        self.assertEqual(solve.icon_env_dir, series / 'increment_build2')
        self.assertEqual(solve.next_env_dir(), series / 'increment_build3')
        self.assertEqual(solve.env_dir_named('baseline'), series / 'baseline')
        with self.assertRaises(HarnessError):
            solve.env_dir_named('increment_build9')

    def test_named_member(self):
        # A capture build next to the reference must not become the current
        # build of the series.
        solve = self.load({'source-dir': '/abs/icon',
                           'build-dir': './workspace/runtime/build/{series}'})
        series = self.root / 'workspace' / 'runtime' / 'build'
        (series / 'baseline').mkdir(parents=True)
        self.assertEqual(solve.member_env_dir('capture-hooks'),
                         series / 'capture-hooks')
        self.assertTrue((series / 'capture-hooks').is_dir())
        self.assertEqual(solve.icon_env_dir, series / 'baseline')
        self.assertEqual(solve.env_dir_named('capture-hooks'),
                         series / 'capture-hooks')
        for bad in ('baseline', 'increment_build4', '../x'):
            with self.assertRaises(HarnessError):
                solve.member_env_dir(bad)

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
        with self.assertRaisesRegex(HarnessError, 'another member'):
            icon.build_options(env, {'fcflags': '-O3'})

    def test_series_token_must_be_last(self):
        solve = self.load({'build-dir': './x/{series}/y'})
        with self.assertRaises(HarnessError):
            solve.build_series_root


if __name__ == '__main__':
    unittest.main()
