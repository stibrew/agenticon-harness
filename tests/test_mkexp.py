import re
import unittest

from harness import mkexp
from tests import support

CONFIG = """# comment
VERSION_ = $$Id: x $$
ENVIRONMENT = gb10_hybrid
EXP_DESCRIPTION = Coupled R2B4 # trailing comment
ATMO_GRID_TYPE = R02B04
OCEAN_GRID_TYPE = R02B04
ATMO_TIME_STEP = PT40S
FINAL_DATE = 2014-01-20T03:00:00
INITIAL_DATE = 2014-01-20

[hiopy]
  venv = $SRC_DIR/experiments/py_env
[jobs]
  [[pre]]
    python3 = $SRC_DIR/experiments/py_env/bin/python
  [[run]]
    [[[hybrid]]]
      [[[[atm]]]]
        exec = $SRC_DIR/experiments/build_dir/icon_gpu_nvhpc-25.9/bin/icon
      [[[[oce]]]]
        exec = $SRC_DIR/experiments/build_dir/icon_cpu_nvhpc-25.9/bin/icon
    [[[processes]]]
      [[[[ocean]]]]
        command = $SRC_DIR/experiments/build_dir/icon_cpu_nvhpc-25.9/bin/icon
"""
GB10 = support.REPO / 'tools' / 'build_and_run_icon' / 'machines' / 'gb10'


class ValuesTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.config = self.root / 'cpl_test.config'
        self.config.write_text(CONFIG)

    def tearDown(self):
        support.remove(self.root)

    def test_top_level_values(self):
        values = mkexp.top_level_values(self.config)
        self.assertEqual(values['EXP_DESCRIPTION'], 'Coupled R2B4')
        self.assertEqual(values['ATMO_TIME_STEP'], 'PT40S')
        self.assertNotIn('venv', values)

    def test_durations_and_dates(self):
        self.assertEqual(mkexp.duration_seconds('PT40S'), 40)
        self.assertEqual(mkexp.duration_seconds('PT12M'), 720)
        self.assertEqual(mkexp.duration_seconds('PT3H'), 10800)
        self.assertEqual(mkexp.duration_seconds('P1D'), 86400)
        values = mkexp.top_level_values(self.config)
        self.assertEqual(mkexp.simulated_seconds(values), 10800)
        self.assertIsNone(mkexp.simulated_seconds({}))

    def test_overrides(self):
        ov = mkexp.parse_overrides(['FINAL_DATE=2014-01-21', 'X=a=b'])
        self.assertEqual(ov['X'], 'a=b')
        with self.assertRaises(ValueError):
            mkexp.parse_overrides(['novalue'])

    def test_prepare_config_rewrites_paths(self):
        env = self.root / 'env'
        for kind in ('gpu', 'cpu'):
            (env / 'build_dir' / f'icon_{kind}_nvhpc-26.1' / 'bin').mkdir(
                parents=True)
        out = mkexp.prepare_config(self.config, env,
                                   env / 'harness' / 'cpl_test_m.config', 'm_env')
        self.assertEqual(out.name, 'cpl_test_m.config')
        text = out.read_text()
        # The machine profile's environment, once, replaces the config's.
        self.assertTrue(text.startswith('ENVIRONMENT = m_env\n'))
        self.assertNotIn('gb10_hybrid', text)
        self.assertIn(f'exec = {env}/build_dir/icon_gpu_nvhpc-26.1/bin/icon',
                      text)
        self.assertIn(f'exec = {env}/build_dir/icon_cpu_nvhpc-26.1/bin/icon',
                      text)
        self.assertIn(
            f'command = {env}/build_dir/icon_cpu_nvhpc-26.1/bin/icon', text)
        self.assertIn(f'venv = {env}/py_env', text)
        self.assertIn(f'python3 = {env}/py_env/bin/python', text)
        self.assertNotIn('$SRC_DIR/experiments', text)

    def _builds(self):
        env = self.root / 'env'
        for kind in ('gpu', 'cpu'):
            (env / 'build_dir' / f'icon_{kind}_nvhpc-26.1' / 'bin').mkdir(
                parents=True)
        return env

    def test_run_layout_follows_the_icon_template(self):
        tmpl = self.root / 'icon' / 'run' / 'mkexp' / 'defaults'
        tmpl.mkdir(parents=True)
        (tmpl / 'DEFAULT.run.tmpl').write_text(
            '#%  for process in JOB.processes.sections|d([]):\n')
        self.assertEqual(mkexp.run_layout(self.root / 'icon'), 'processes')
        (tmpl / 'DEFAULT.run.tmpl').write_text('#% if JOB.hybrid:\n')
        self.assertEqual(mkexp.run_layout(self.root / 'icon'), 'hybrid')

    def test_prepare_environment_processes_layout(self):
        env = self._builds()
        stale = self.root / 'overlay' / 'mkexp' / 'environments'
        stale.mkdir(parents=True)
        (stale / 'run_gb10_hybrid.tmpl').write_text('legacy')
        out = mkexp.prepare_environment(GB10, self.root / 'overlay', env)
        text = (out / 'gb10_hybrid.config').read_text()
        self.assertIn(
            f'command = {env}/build_dir/icon_gpu_nvhpc-26.1/bin/icon', text)
        # The ocean process runs $OCEAN_COMMAND, the CPU build by default, so
        # an experiment can name another ocean executable (the C++ coupling
        # stub of stibrew/icon_ocean_port#18) with OCEAN_COMMAND=<path>.
        self.assertIn(
            f'OCEAN_COMMAND = {env}/build_dir/icon_cpu_nvhpc-26.1/bin/icon',
            text)
        self.assertIn('command = $OCEAN_COMMAND', text)
        self.assertIn('use_mpmd = false', text)
        self.assertNotIn('mpmd-launch', text)
        self.assertFalse((out / 'run_gb10_hybrid.tmpl').exists())

    def test_prepare_environment_legacy_points_at_launcher(self):
        env = self._builds()
        legacy = GB10 / 'legacy'
        out = mkexp.prepare_environment(legacy, self.root / 'overlay', env)
        text = (out / 'gb10_hybrid.config').read_text()
        self.assertIn(f'command = {legacy / "mpmd-launch.sh"}', text)
        self.assertTrue((out / 'run_gb10_hybrid.tmpl').is_file())

    def test_gcc_environment_fills_cpus_and_input_root(self):
        gcc = GB10.parent / 'generic'
        env = self.root / 'env'
        (env / 'build_dir' / 'icon_cpu_gcc-13.3.0' / 'bin').mkdir(parents=True)
        out = mkexp.prepare_environment(gcc, self.root / 'overlay', env,
                                        {'cpus': 8, 'input_root': '/data'})
        text = (out / 'generic_cpu.config').read_text()
        self.assertIn('INPUT_ROOT = /data\n', text)
        self.assertIn('CPUS = 8\n', text)
        self.assertIn(
            f'command = {env}/build_dir/icon_cpu_gcc-13.3.0/bin/icon', text)
        self.assertNotIn('{', text.split('[jobs]')[0])
        # The rank split, evaluated the way mkexp does with $CPUS and
        # is_set() substituted: half each when coupled, all for one.
        exprs = re.findall(r'^\s*tasks = eval\((.*)\)$', text, re.M)
        self.assertEqual(len(exprs), 2)

        def ranks(atmo, ocean):
            names = {'$WITH_ATMO': atmo, '$WITH_OCEAN': ocean}
            return [eval(e.replace("'$CPUS'", "'8'"),
                         {'is_set': lambda v: names[v]}) for e in exprs]
        self.assertEqual(ranks(True, True), [4, 4])
        self.assertEqual(ranks(True, False), [8, 0])
        self.assertEqual(ranks(False, True), [0, 8])


if __name__ == '__main__':
    unittest.main()
