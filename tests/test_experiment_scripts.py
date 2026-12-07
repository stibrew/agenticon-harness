"""icon experiment registers the scripts mkexp wrote, wherever MODEL_ROOT put them.

Repeated runs and ensemble members of one experiment share an EXP_ID and are
kept apart by MODEL_ROOT; if the harness registered the default root instead,
every run would overwrite the reference outputs a baseline pins.
"""
import json
import unittest

from harness import HarnessError, icon
from harness.config import Solve
from tests import support

# Stands in for utils/mkexp/mkexp: writes <MODEL_ROOT>/<EXP_ID>/scripts/
# <EXP_ID>.run_start, the layout an experiment config with
# EXP_SUBDIR = $EXP_ID produces.
FAKE_MKEXP = '''#!/usr/bin/env python3
import sys
from pathlib import Path
config = Path(sys.argv[1])
ov = dict(a.split('=', 1) for a in sys.argv[2:])
exp = ov.get('EXP_ID', config.stem)
scripts = Path(ov['MODEL_ROOT']) / exp / 'scripts'
scripts.mkdir(parents=True, exist_ok=True)
(scripts / f'{exp}.run_start').write_text('#!/bin/sh\\n')
'''


class ModelRootScriptsTest(unittest.TestCase):

    def setUp(self):
        self.root = support.make_root()
        self.src = self.root / 'icon'
        (self.src / 'utils' / 'mkexp').mkdir(parents=True)
        (self.src / 'configure').write_text('')
        mkexp = self.src / 'utils' / 'mkexp' / 'mkexp'
        mkexp.write_text(FAKE_MKEXP)
        mkexp.chmod(0o755)
        self.tmpl = self.src / 'run' / 'mkexp' / 'defaults'
        self.tmpl.mkdir(parents=True)
        (self.tmpl / 'DEFAULT.run.tmpl').write_text(
            '#%  for process in JOB.processes.sections|d([]):\n')
        self.env = self.root / 'build' / 'baseline'
        run = self.env / 'build_dir' / 'icon_cpu_test' / 'run'
        run.mkdir(parents=True)
        (run / 'SETUP.config').write_text(f'abs_top_srcdir = {self.src}\n')
        self.config = self.root / 'oce_exp.config'
        self.config.write_text('INITIAL_DATE = 2010-01-01T00:00:00Z\n')
        solve = json.loads((self.root / 'solve.json').read_text())
        solve['icon'] = {'source-dir': str(self.src), 'machine': 'gb10'}
        (self.root / 'solve.json').write_text(json.dumps(solve))
        self.solve = Solve.load(self.root)

    def tearDown(self):
        support.remove(self.root)

    def generate(self, *overrides):
        return icon.generate_experiment(self.solve, str(self.config),
                                        overrides, build='cpu',
                                        env_dir=self.env)

    def test_default_root_is_registered(self):
        exp, scripts = self.generate()
        # The id names the machine, so baselines stay per machine.
        self.assertEqual(exp, 'oce_exp_gb10')
        self.assertEqual(scripts,
                         self.env / 'oce_exp_gb10' / 'oce_exp_gb10' / 'scripts')
        config = self.env / 'harness' / 'oce_exp_gb10.config'
        self.assertTrue(config.read_text().startswith(
            'ENVIRONMENT = gb10_hybrid\n'))

    def test_machine_suffix_is_not_doubled(self):
        named = self.root / 'oce_exp_gb10.config'
        named.write_text(self.config.read_text())
        exp, _ = icon.generate_experiment(self.solve, str(named), (),
                                          build='cpu', env_dir=self.env)
        self.assertEqual(exp, 'oce_exp_gb10')

    def test_model_root_override_is_registered_over_older_default(self):
        self.generate()  # an earlier run in the default root
        member = self.root / 'build' / 'baseline' / 'oce_exp_m1'
        exp, scripts = self.generate(f'MODEL_ROOT={member}')
        self.assertEqual(scripts, member / 'oce_exp_gb10' / 'scripts')
        values = icon.experiment_values(self.solve, exp, self.env)
        self.assertEqual(values['scripts_dir'], str(scripts))


    def test_icon_before_the_processes_template_is_refused(self):
        (self.tmpl / 'DEFAULT.run.tmpl').write_text('#% if JOB.hybrid:\n')
        solve = Solve.load(self.root)
        with self.assertRaisesRegex(HarnessError, 'no longer supports'):
            icon.generate_experiment(solve, str(self.config), (),
                                     build='cpu', env_dir=self.env)



class UsesGpuTest(unittest.TestCase):

    def test_cpu_builds_are_not_sampled(self):
        self.assertFalse(icon.uses_gpu({'build_kind': 'cpu'}))
        self.assertFalse(icon.uses_gpu({'build': {'kind': 'cpu'}}))
        self.assertTrue(icon.uses_gpu({'build_kind': 'gpu'}))
        # Records from before 0.12 carry neither; they were GPU runs.
        self.assertTrue(icon.uses_gpu({}))


if __name__ == '__main__':
    unittest.main()
